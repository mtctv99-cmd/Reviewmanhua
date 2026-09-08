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
    pipeline: wgpu::ComputePipeline,
    bind_group_layout: wgpu::BindGroupLayout,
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

        log::info!("GpuRenderer: wgpu adapter '{}' initialized", adapter.get_info().name);
        Some(Self {
            device: Arc::new(device),
            queue: Arc::new(queue),
            pipeline,
            bind_group_layout,
        })
    }

    /// Render 1 frame bicubic trên GPU — trả RGB24 (out_w*out_h*3)
    /// src_packed: Vec<u32> mỗi pixel pack 0xFF_R_G_B (A=255)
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
        let src_buf = self.device.create_buffer_init(&wgpu::util::BufferInitDescriptor {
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

        let params = GpuParams {
            src_w,
            src_h,
            out_w,
            out_h,
            tx,
            ty,
            inv_s,
            _pad: 0.0,
        };
        let param_buf = self.device.create_buffer_init(&wgpu::util::BufferInitDescriptor {
            label: Some("param_buf"),
            contents: bytemuck::bytes_of(&params),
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

        let mut encoder = self.device.create_command_encoder(&wgpu::CommandEncoderDescriptor {
            label: Some("bicubic_encoder"),
        });
        {
            let mut pass = encoder.begin_compute_pass(&wgpu::ComputePassDescriptor {
                label: Some("bicubic_pass"),
                timestamp_writes: None,
            });
            pass.set_pipeline(&self.pipeline);
            pass.set_bind_group(0, &bind_group, &[]);
            let wg_x = (out_w + 15) / 16;
            let wg_y = (out_h + 15) / 16;
            pass.dispatch_workgroups(wg_x, wg_y, 1);
        }

        // Staging buffer để map_read
        let staging = self.device.create_buffer(&wgpu::BufferDescriptor {
            label: Some("staging"),
            size: (dst_len * 4) as u64,
            usage: wgpu::BufferUsages::MAP_READ | wgpu::BufferUsages::COPY_DST,
            mapped_at_creation: false,
        });
        encoder.copy_buffer_to_buffer(&dst_buf, 0, &staging, 0, (dst_len * 4) as u64);
        self.queue.submit(Some(encoder.finish()));
        self.device.poll(wgpu::Maintain::Wait);

        // Map async (block_on cho sync context spawn_blocking)
        let staging_slice = staging.slice(..);
        let (tx_, rx) = std::sync::mpsc::channel();
        staging_slice.map_async(wgpu::MapMode::Read, move |res| {
            let _ = tx_.send(res);
        });
        self.device.poll(wgpu::Maintain::Wait);
        rx.recv()
            .map_err(|e| anyhow!("GPU map channel lỗi: {:?}", e))?
            .map_err(|e| anyhow!("GPU map_async lỗi: {:?}", e))?;

        let data = staging_slice.get_mapped_range();
        let packed: Vec<u32> = bytemuck::cast_slice(&data).to_vec();
        drop(data);
        staging.unmap();

        // Chuyển packed RGBA -> RGB24
        let mut rgb = Vec::with_capacity((out_w * out_h * 3) as usize);
        for p in packed {
            rgb.push(((p >> 16) & 0xFF) as u8); // R
            rgb.push(((p >> 8) & 0xFF) as u8);  // G
            rgb.push((p & 0xFF) as u8);         // B
        }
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
