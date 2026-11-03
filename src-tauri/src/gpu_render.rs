use anyhow::{anyhow, Result};
use bytemuck::{Pod, Zeroable};
use std::sync::Arc;
use wgpu::util::DeviceExt;

/// Params cho mỗi frame Ken Burns — 16 bytes aligned cho uniform buffer
#[repr(C)]
#[derive(Clone, Copy, Pod, Zeroable)]
struct GpuParams {
    src_w: u32,
    src_h: u32,
    out_w: u32,
    out_h: u32,
    tx: f32,
    ty: f32,
    inv_s: f32,
    _pad: f32,
}

/// Renderer GPU cho bicubic Ken Burns — wgpu compute shader
/// Fallback về CPU nếu không có adapter
pub struct GpuRenderer {
    device: Arc<wgpu::Device>,
    queue: Arc<wgpu::Queue>,
    pipeline: Arc<wgpu::ComputePipeline>,
    bind_group_layout: Arc<wgpu::BindGroupLayout>,
}

/// Session giữ cố định texture ảnh nguồn và staging buffers cho 1 Scene trên VRAM
/// Không cấp phát lại bộ nhớ trong vòng lặp frame (giảm >95% overhead PCIe/VRAM)
pub struct GpuSceneSession {
    device: Arc<wgpu::Device>,
    queue: Arc<wgpu::Queue>,
    pipeline: Arc<wgpu::ComputePipeline>,
    bind_group: wgpu::BindGroup,
    param_buf: wgpu::Buffer,
    dst_buf: wgpu::Buffer,
    staging_buf: wgpu::Buffer,
    out_w: u32,
    out_h: u32,
    src_w: u32,
    src_h: u32,
}

impl GpuSceneSession {
    /// Render 1 frame thẳng vào buffer RGB24 đích (tránh clone/cấp phát heap)
    pub fn render_frame_into(
        &mut self,
        tx: f32,
        ty: f32,
        inv_s: f32,
        target_rgb: &mut [u8],
    ) -> Result<()> {
        let params = GpuParams {
            src_w: self.src_w,
            src_h: self.src_h,
            out_w: self.out_w,
            out_h: self.out_h,
            tx,
            ty,
            inv_s,
            _pad: 0.0,
        };
        self.queue
            .write_buffer(&self.param_buf, 0, bytemuck::bytes_of(&params));

        let mut encoder = self
            .device
            .create_command_encoder(&wgpu::CommandEncoderDescriptor {
                label: Some("bicubic_frame_encoder"),
            });
        {
            let mut pass = encoder.begin_compute_pass(&wgpu::ComputePassDescriptor {
                label: Some("bicubic_pass"),
                timestamp_writes: None,
            });
            pass.set_pipeline(&self.pipeline);
            pass.set_bind_group(0, &self.bind_group, &[]);
            let wg_x = (self.out_w + 15) / 16;
            let wg_y = (self.out_h + 15) / 16;
            pass.dispatch_workgroups(wg_x, wg_y, 1);
        }

        let dst_bytes = (self.out_w * self.out_h * 4) as u64;
        encoder.copy_buffer_to_buffer(&self.dst_buf, 0, &self.staging_buf, 0, dst_bytes);
        self.queue.submit(Some(encoder.finish()));

        let staging_slice = self.staging_buf.slice(..);
        let (tx_, rx) = std::sync::mpsc::channel();
        staging_slice.map_async(wgpu::MapMode::Read, move |res| {
            let _ = tx_.send(res);
        });
        self.device.poll(wgpu::Maintain::Wait);
        rx.recv()
            .map_err(|e| anyhow!("GPU map channel lỗi: {:?}", e))?
            .map_err(|e| anyhow!("GPU map_async lỗi: {:?}", e))?;

        {
            let data = staging_slice.get_mapped_range();
            let packed: &[u32] = bytemuck::cast_slice(&data);
            for (p, pix) in packed.iter().zip(target_rgb.chunks_exact_mut(3)) {
                pix[0] = ((p >> 16) & 0xFF) as u8;
                pix[1] = ((p >> 8) & 0xFF) as u8;
                pix[2] = (p & 0xFF) as u8;
            }
        }
        self.staging_buf.unmap();

        Ok(())
    }
}

impl GpuRenderer {
    /// Thử khởi tạo GPU — trả None nếu không có adapter (headless CI, VM)
    pub fn try_new() -> Option<Arc<Self>> {
        // Block_on vì RenderEngine::new() là sync
        pollster::block_on(Self::try_new_async()).map(Arc::new)
    }

    async fn try_new_async() -> Option<Self> {
        let instance = wgpu::Instance::new(&wgpu::InstanceDescriptor {
            backends: wgpu::Backends::all(),
            ..Default::default()
        });
        let adapter = instance
            .request_adapter(&wgpu::RequestAdapterOptions {
                power_preference: wgpu::PowerPreference::HighPerformance,
                compatible_surface: None,
                force_fallback_adapter: false,
            })
            .await?;
        let (device, queue) = adapter
            .request_device(
                &wgpu::DeviceDescriptor {
                    label: Some("mk-studio-gpu"),
                    required_features: wgpu::Features::empty(),
                    required_limits: wgpu::Limits::default(),
                    memory_hints: wgpu::MemoryHints::Performance,
                },
                None,
            )
            .await
            .ok()?;

        let shader = device.create_shader_module(wgpu::ShaderModuleDescriptor {
            label: Some("bicubic_wgsl"),
            source: wgpu::ShaderSource::Wgsl(include_str!("gpu_bicubic.wgsl").into()),
        });

        let bind_group_layout = device.create_bind_group_layout(&wgpu::BindGroupLayoutDescriptor {
            label: Some("bicubic_bgl"),
            entries: &[
                wgpu::BindGroupLayoutEntry {
                    binding: 0,
                    visibility: wgpu::ShaderStages::COMPUTE,
                    ty: wgpu::BindingType::Buffer {
                        ty: wgpu::BufferBindingType::Storage { read_only: true },
                        has_dynamic_offset: false,
                        min_binding_size: None,
                    },
                    count: None,
                },
                wgpu::BindGroupLayoutEntry {
                    binding: 1,
                    visibility: wgpu::ShaderStages::COMPUTE,
                    ty: wgpu::BindingType::Buffer {
                        ty: wgpu::BufferBindingType::Storage { read_only: false },
                        has_dynamic_offset: false,
                        min_binding_size: None,
                    },
                    count: None,
                },
                wgpu::BindGroupLayoutEntry {
                    binding: 2,
                    visibility: wgpu::ShaderStages::COMPUTE,
                    ty: wgpu::BindingType::Buffer {
                        ty: wgpu::BufferBindingType::Uniform,
                        has_dynamic_offset: false,
                        min_binding_size: None,
                    },
                    count: None,
                },
            ],
        });

        let pipeline_layout = device.create_pipeline_layout(&wgpu::PipelineLayoutDescriptor {
            label: Some("bicubic_pl"),
            bind_group_layouts: &[&bind_group_layout],
            push_constant_ranges: &[],
        });

        let pipeline = device.create_compute_pipeline(&wgpu::ComputePipelineDescriptor {
            label: Some("bicubic_pipeline"),
            layout: Some(&pipeline_layout),
            module: &shader,
            entry_point: Some("main"),
            compilation_options: wgpu::PipelineCompilationOptions::default(),
            cache: None,
        });

        log::info!(
            "GpuRenderer: wgpu adapter '{}' initialized",
            adapter.get_info().name
        );
        Some(Self {
            device: Arc::new(device),
            queue: Arc::new(queue),
            pipeline: Arc::new(pipeline),
            bind_group_layout: Arc::new(bind_group_layout),
        })
    }

    /// Khởi tạo session render cố định cho 1 Scene (upload ảnh gốc 1 lần duy nhất)
    pub fn create_scene_session(
        &self,
        src_packed: &[u32],
        src_w: u32,
        src_h: u32,
        out_w: u32,
        out_h: u32,
    ) -> Result<GpuSceneSession> {
        let src_buf = self
            .device
            .create_buffer_init(&wgpu::util::BufferInitDescriptor {
                label: Some("src_buf"),
                contents: bytemuck::cast_slice(src_packed),
                usage: wgpu::BufferUsages::STORAGE,
            });

        let dst_len = (out_w * out_h) as usize;
        let dst_buf = self.device.create_buffer(&wgpu::BufferDescriptor {
            label: Some("dst_buf"),
            size: (dst_len * 4) as u64,
            usage: wgpu::BufferUsages::STORAGE | wgpu::BufferUsages::COPY_SRC,
            mapped_at_creation: false,
        });

        let staging_buf = self.device.create_buffer(&wgpu::BufferDescriptor {
            label: Some("staging_buf"),
            size: (dst_len * 4) as u64,
            usage: wgpu::BufferUsages::MAP_READ | wgpu::BufferUsages::COPY_DST,
            mapped_at_creation: false,
        });

        let initial_params = GpuParams {
            src_w,
            src_h,
            out_w,
            out_h,
            tx: 0.0,
            ty: 0.0,
            inv_s: 1.0,
            _pad: 0.0,
        };
        let param_buf = self
            .device
            .create_buffer_init(&wgpu::util::BufferInitDescriptor {
                label: Some("param_buf"),
                contents: bytemuck::bytes_of(&initial_params),
                usage: wgpu::BufferUsages::UNIFORM | wgpu::BufferUsages::COPY_DST,
            });

        let bind_group = self.device.create_bind_group(&wgpu::BindGroupDescriptor {
            label: Some("bicubic_bg"),
            layout: &self.bind_group_layout,
            entries: &[
                wgpu::BindGroupEntry {
                    binding: 0,
                    resource: src_buf.as_entire_binding(),
                },
                wgpu::BindGroupEntry {
                    binding: 1,
                    resource: dst_buf.as_entire_binding(),
                },
                wgpu::BindGroupEntry {
                    binding: 2,
                    resource: param_buf.as_entire_binding(),
                },
            ],
        });

        Ok(GpuSceneSession {
            device: self.device.clone(),
            queue: self.queue.clone(),
            pipeline: self.pipeline.clone(),
            bind_group,
            param_buf,
            dst_buf,
            staging_buf,
            out_w,
            out_h,
            src_w,
            src_h,
        })
    }

    /// Render 1 frame bicubic trên GPU — trả RGB24 (out_w*out_h*3)
    /// Giữ tương thích ngược cho unit test
    pub fn render_frame(
        &self,
        src_packed: &[u32],
        src_w: u32,
        src_h: u32,
        out_w: u32,
        out_h: u32,
        tx: f32,
        ty: f32,
        inv_s: f32,
    ) -> Result<Vec<u8>> {
        let mut session = self.create_scene_session(src_packed, src_w, src_h, out_w, out_h)?;
        let mut rgb = vec![0u8; (out_w * out_h * 3) as usize];
        session.render_frame_into(tx, ty, inv_s, &mut rgb)?;
        Ok(rgb)
    }

    /// Pack RGB bytes (3 per pixel) thành u32 0xFF_R_G_B để upload lên GPU
    pub fn pack_rgb(src_raw: &[u8]) -> Vec<u32> {
        src_raw
            .chunks_exact(3)
            .map(|c| 0xFF00_0000u32 | ((c[0] as u32) << 16) | ((c[1] as u32) << 8) | (c[2] as u32))
            .collect()
    }
}
