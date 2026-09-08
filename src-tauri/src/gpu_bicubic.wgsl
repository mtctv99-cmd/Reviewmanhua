// Bicubic Catmull-Rom (a = -0.75) — port từ render_engine.rs cubic_weight + reflect_index
// Mỗi thread xử lý 1 pixel output

struct Params {
    src_w: u32,
    src_h: u32,
    out_w: u32,
    out_h: u32,
    tx: f32,
    ty: f32,
    inv_s: f32,
    _pad: f32,
}

@group(0) @binding(0) var<storage, read> src: array<u32>;
@group(0) @binding(1) var<storage, read_write> dst: array<u32>;
@group(0) @binding(2) var<uniform> params: Params;

fn cubic_weight(t: f32) -> f32 {
    let a: f32 = -0.75;
    let at = abs(t);
    if (at <= 1.0) {
        return (a + 2.0) * at * at * at - (a + 3.0) * at * at + 1.0;
    } else if (at < 2.0) {
        return a * at * at * at - 5.0 * a * at * at + 8.0 * a * at - 4.0 * a;
    } else {
        return 0.0;
    }
}

fn reflect_index(idx: i32, max_len: u32) -> u32 {
    if (max_len <= 1u) { return 0u; }
    let len_i = i32(max_len);
    if (idx < 0) {
        let v = -idx;
        if (v >= len_i) { return u32(len_i - 1); }
        return u32(v);
    } else if (idx >= len_i) {
        let v = 2 * len_i - 2 - idx;
        if (v < 0) { return 0u; }
        if (v >= len_i) { return u32(len_i - 1); }
        return u32(v);
    } else {
        return u32(idx);
    }
}

@compute @workgroup_size(16, 16, 1)
fn main(@builtin(global_invocation_id) gid: vec3<u32>) {
    if (gid.x >= params.out_w || gid.y >= params.out_h) { return; }

    let x_dst = f32(gid.x);
    let y_dst = f32(gid.y);
    let x_src = (x_dst - params.tx) * params.inv_s;
    let y_src = (y_dst - params.ty) * params.inv_s;

    let x_base = i32(floor(x_src));
    let y_base = i32(floor(y_src));
    let fx = x_src - floor(x_src);
    let fy = y_src - floor(y_src);

    var wx: array<f32, 4>;
    wx[0] = cubic_weight(1.0 + fx);
    wx[1] = cubic_weight(fx);
    wx[2] = cubic_weight(1.0 - fx);
    wx[3] = cubic_weight(2.0 - fx);

    var wy: array<f32, 4>;
    wy[0] = cubic_weight(1.0 + fy);
    wy[1] = cubic_weight(fy);
    wy[2] = cubic_weight(1.0 - fy);
    wy[3] = cubic_weight(2.0 - fy);

    var r: f32 = 0.0;
    var g: f32 = 0.0;
    var b: f32 = 0.0;

    for (var j: i32 = 0; j < 4; j++) {
        let y_idx = reflect_index(y_base + j - 1, params.src_h);
        let wyv = wy[j];
        let row_off = y_idx * params.src_w;
        for (var i: i32 = 0; i < 4; i++) {
            let x_idx = reflect_index(x_base + i - 1, params.src_w);
            let w = wyv * wx[i];
            let packed = src[row_off + x_idx];
            // packed 0xFF_R_G_B
            let pr = f32((packed >> 16u) & 0xFFu);
            let pg = f32((packed >> 8u) & 0xFFu);
            let pb = f32(packed & 0xFFu);
            r += pr * w;
            g += pg * w;
            b += pb * w;
        }
    }

    let ri = u32(clamp(round(r), 0.0, 255.0));
    let gi = u32(clamp(round(g), 0.0, 255.0));
    let bi = u32(clamp(round(b), 0.0, 255.0));
    let out_packed: u32 = (0xFFu << 24u) | (ri << 16u) | (gi << 8u) | bi;
    let out_idx = gid.y * params.out_w + gid.x;
    dst[out_idx] = out_packed;
}
