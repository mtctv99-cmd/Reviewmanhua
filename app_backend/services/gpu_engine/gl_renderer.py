"""OpenGL GLSL Shader Renderer for Ken Burns & Blur Contain.

Ghi chú (2026-08): KHÔNG nối vào pipeline dựng segment — đường zoom hiện dùng
ffmpeg zoompan (nhanh hơn + không cần kéo frame từ GPU về RAM). Module này giữ
làm nền cho hiệu ứng phức tạp sau này (chuyển cảnh, warp) mà filter ffmpeg
không diễn tả nổi.

Số đo readback (đã đo, 300 frame 1280×720): fbo.read RGB 5.91ms, RGBA 3.95ms,
read_into(bytearray) 2.83ms, read_into(numpy) 2.79ms. PBO double-buffer PHẢN
TÁC DỤNG (19-21ms) qua moderngl vì Buffer.read() map ngược về RAM. Khi dùng
lại: đọc RGBA + read_into vào buffer cấp sẵn + ffmpeg nhận thẳng -pix_fmt rgba
(4.49 → 2.79 ms/frame).
"""

import logging
from typing import Tuple

import numpy as np

logger = logging.getLogger(__name__)

_VERT_SHADER = """
#version 330
in vec2 in_position;
in vec2 in_texcoord;
out vec2 v_texcoord;
void main() {
    v_texcoord = in_texcoord;
    gl_Position = vec4(in_position, 0.0, 1.0);
}
"""

_KEN_BURNS_FRAG_SHADER = """
#version 330
uniform sampler2D u_texture;
uniform vec4 u_crop; // x1, y1, x2, y2 (normalized)
in vec2 v_texcoord;
out vec4 fragColor;
void main() {
    vec2 uv = mix(u_crop.xy, u_crop.zw, v_texcoord);
    fragColor = texture(u_texture, uv);
}
"""

_BLUR_CONTAIN_FRAG_SHADER = """
#version 330
uniform sampler2D u_texture;
uniform vec2 u_resolution;
uniform vec2 u_img_resolution;
uniform float u_blur_radius;
in vec2 v_texcoord;
out vec4 fragColor;

void main() {
    vec2 uv = v_texcoord;
    float target_aspect = u_resolution.x / u_resolution.y;
    float img_aspect = u_img_resolution.x / u_img_resolution.y;

    // Background blur (cover)
    vec4 bg_color = vec4(0.0);
    float total = 0.0;
    vec2 texel = 1.0 / u_resolution;
    int r = int(u_blur_radius);

    // Simple box blur approximation for bg
    for (int x = -r; x <= r; x += 2) {
        for (int y = -r; y <= r; y += 2) {
            bg_color += texture(u_texture, uv + vec2(x, y) * texel);
            total += 1.0;
        }
    }
    bg_color /= total;
    bg_color.rgb *= 0.6; // Darken bg slightly

    // Foreground contain calculation
    vec2 scale = vec2(1.0);
    if (img_aspect > target_aspect) {
        scale = vec2(1.0, target_aspect / img_aspect);
    } else {
        scale = vec2(img_aspect / target_aspect, 1.0);
    }

    vec2 fg_uv = (uv - vec2(0.5)) / scale + vec2(0.5);

    if (fg_uv.x >= 0.0 && fg_uv.x <= 1.0 && fg_uv.y >= 0.0 && fg_uv.y <= 1.0) {
        vec4 fg_color = texture(u_texture, fg_uv);
        fragColor = mix(bg_color, fg_color, fg_color.a);
    } else {
        fragColor = bg_color;
    }
}
"""


class GLRenderer:
    """Renders Ken Burns & Aspect Blur Contain using ModernGL Offscreen Framebuffer."""

    def __init__(self, width: int = 1920, height: int = 1080) -> None:
        import moderngl  # type: ignore

        self.width = width
        self.height = height
        self.ctx = moderngl.create_standalone_context()
        self.fbo = self.ctx.framebuffer(
            color_attachments=[self.ctx.texture((width, height), 4)]
        )

        vertices = np.array(
            [
                # pos(x,y), uv(u,v)
                -1.0, -1.0, 0.0, 1.0,
                 1.0, -1.0, 1.0, 1.0,
                -1.0,  1.0, 0.0, 0.0,
                 1.0,  1.0, 1.0, 0.0,
            ],
            dtype="f4",
        )
        self.vbo = self.ctx.buffer(vertices.tobytes())

        self.prog_kb = self.ctx.program(
            vertex_shader=_VERT_SHADER,
            fragment_shader=_KEN_BURNS_FRAG_SHADER,
        )
        self.vao_kb = self.ctx.vertex_array(self.prog_kb, [(self.vbo, "2f 2f", "in_position", "in_texcoord")])

        self.prog_blur = self.ctx.program(
            vertex_shader=_VERT_SHADER,
            fragment_shader=_BLUR_CONTAIN_FRAG_SHADER,
        )
        self.vao_blur = self.ctx.vertex_array(self.prog_blur, [(self.vbo, "2f 2f", "in_position", "in_texcoord")])

    def render_ken_burns(self, image_np: np.ndarray, crop_rect: Tuple[float, float, float, float]) -> np.ndarray:
        """
        Render image with crop_rect (x1, y1, x2, y2) normalized [0..1].
        Returns RGBA numpy array (H, W, 4).
        """
        self.fbo.use()
        self.ctx.clear(0.0, 0.0, 0.0, 0.0)

        h, w, c = image_np.shape
        texture = self.ctx.texture((w, h), c, image_np.tobytes())
        texture.use(0)

        self.prog_kb["u_texture"].value = 0
        self.prog_kb["u_crop"].value = crop_rect
        self.vao_kb.render(mode=self.ctx.TRIANGLE_STRIP)

        raw = self.fbo.read(components=4)
        texture.release()

        return np.frombuffer(raw, dtype=np.uint8).reshape((self.height, self.width, 4))

    def render_blur_contain(self, image_np: np.ndarray, blur_radius: float = 10.0, texture: any = None) -> np.ndarray:
        """
        Render aspect ratio contain with blurred background.
        Returns RGBA numpy array (H, W, 4). Pass texture object to reuse across frames.
        """
        self.fbo.use()
        self.ctx.clear(0.0, 0.0, 0.0, 0.0)

        h, w, c = image_np.shape
        created_tex = False
        if texture is None:
            texture = self.ctx.texture((w, h), c, image_np.tobytes())
            created_tex = True
        texture.use(0)

        self.prog_blur["u_texture"].value = 0
        self.prog_blur["u_resolution"].value = (float(self.width), float(self.height))
        self.prog_blur["u_img_resolution"].value = (float(w), float(h))
        self.prog_blur["u_blur_radius"].value = float(blur_radius)
        self.vao_blur.render(mode=self.ctx.TRIANGLE_STRIP)

        raw = self.fbo.read(components=4)
        if created_tex:
            texture.release()

        return np.frombuffer(raw, dtype=np.uint8).reshape((self.height, self.width, 4))

    def close(self) -> None:
        """Release OpenGL resources."""
        self.vbo.release()
        self.fbo.release()
        self.ctx.release()
