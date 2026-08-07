# Kiến Trúc Hệ Thống & Luồng Hoạt Động (MK Studio)

Tài liệu này cung cấp sơ đồ trực quan (sử dụng Mermaid) về cách hoạt động của ứng dụng **MK Studio**. Các AI Coding Assistants nên đọc tài liệu này trước để hiểu rõ luồng đi của dữ liệu trước khi sửa đổi bất kỳ module nào.

---

## 1. Tổng Quan Kiến Trúc (System Architecture)

Ứng dụng hoạt động theo mô hình Desktop App lai (Hybrid Desktop App), gồm 3 thành phần chính:

```mermaid
graph TD
    subgraph Frontend [React Renderer (Vite + TSX)]
        UI["Giao diện UI (App.tsx)"]
        Client["HTTP Client (client.ts)"]
        ES["Event Stream Listener (useEventStream)"]
    end

    subgraph NativeBridge [Electron Process]
        Preload["Preload Bridge (preload.ts)"]
        MainProc["Electron Main (main.ts)"]
        WinMgr["Quản lý Cửa sổ (Window Manager)"]
    end

    subgraph Backend [Python FastAPI Backend]
        API["FastAPI Routes (api/routes/)"]
        SC["Service Container (service_container.py)"]
        JobMgr["Job Manager (jobs/manager.py)"]
        EventHub["Event Hub (events/hub.py)"]
    end

    %% Tương tác
    UI -->|Gọi API| Client
    Client -->|HTTP Request| API
    UI -->|Gọi Native APIs| Preload
    Preload -->|IPC Send/Invoke| MainProc
    MainProc -->|Spawn/Manage| Backend
    MainProc -->|Điều khiển| WinMgr
    API -->|Gọi Service Singletons| SC
    ES -->|SSE Connection| API
    EventHub -->|Publish Events| API
```

---

## 2. Luồng Khởi Động & Khởi Tạo (Boot & Bootstrap Flow)

Khi người dùng mở ứng dụng, quá trình khởi động diễn ra theo trình tự sau:

```mermaid
sequenceDiagram
    participant User as Người dùng
    participant Electron as Electron Main
    participant Python as Python Backend
    participant React as React Renderer

    User->>Electron: Mở ứng dụng MK Studio
    Electron->>Python: Khởi chạy tiến trình Backend (port 8765)
    Note over Python: Lifespan warmup & Khởi tạo Service Container
    Electron->>React: Tải giao diện Renderer (Vite)
    React->>Python: Gọi GET /health (kiểm tra trạng thái)
    Python-->>React: Trả về 200 OK (Backend sẵn sàng)
    React->>Python: Gọi POST /bootstrap (Tải cấu hình ban đầu)
    Python-->>React: Trả về App Config, Project MRU & Tool Catalog
    React->>User: Hiển thị Màn hình Khởi đầu (Start Screen)
```

---

## 3. Luồng Tải & Cắt Ảnh (Download & Crop Workflow)

Quy trình tải tài nguyên truyện tranh (Comic/Manhwa) và cắt ghép thành các khung ảnh (Frames):

```mermaid
graph TD
    Start([Bắt đầu Workflow]) --> Launch[Mở từ Start Screen / Editor]
    Launch --> CreateSession[Khởi tạo Session: POST /session]
    
    %% Nạp ảnh
    CreateSession --> Choice{Nguồn ảnh}
    Choice -->|Tải từ URL| Download[Tải ảnh tự động: POST /download]
    Choice -->|Nhập thư mục| Import[Nhập từ máy: POST /load-from-dir]
    
    %% Xử lý Crop
    Download --> Preview[Hiển thị ảnh ghép trên Canvas]
    Import --> Preview
    
    Preview --> Suggest[Gợi ý Cắt tự động: POST /suggest]
    Suggest -->|1. Heuristic| FastCut[Áp dụng các đường cắt cơ bản cực nhanh]
    Suggest -->|2. AI Vision Async| AICut[Kích hoạt xử lý ngầm các phân đoạn dài > 1500px]
    AICut -->|SSE Events| SSE[Nhận đường cắt chi tiết & Vùng quảng cáo cần loại bỏ]
    
    %% Finalize
    FastCut --> UserAdjust[Người dùng điều chỉnh đường cắt thủ công]
    SSE --> UserAdjust
    UserAdjust --> SaveCrop[Lưu nháp / Save Session: POST /crop/save]
    
    SaveCrop --> Finalize{Chế độ hoàn tất}
    Finalize -->|Chỉ lưu ảnh| ExportDir[Xuất ra thư mục: POST /finalize]
    Finalize -->|Tạo dự án mới| CreateProj[Tạo MK Project & Import: POST /finalize]
    Finalize -->|Thêm vào dự án hiện tại| AppendProj[Nối tiếp vào cuối project mở: POST /finalize]
```

---

## 4. Luồng Biên Kịch Kịch Bản bằng AI (AI Narration Pipeline)

Quy trình tự động hóa phân tích hình ảnh và viết lời thoại/dẫn truyện bằng AI, gồm 5 trạm tuần tự:

```mermaid
graph TD
    Start([Kích hoạt AI Pipeline]) --> BatchJob[Khởi chạy Job: NarrationPipelineService]

    %% Trạm 1: Vision
    BatchJob --> Vision[Trạm 1: Vision - vision_stream.py]
    subgraph Station1 [Trạm 1: Vision - Phân tích hình ảnh]
        Vision -->|Mỗi Frame| VisionCall[Gọi LLM Vision API]
        VisionCall -->|Output| FrameData["- Mô tả cảnh vật\n- Nhận diện OCR\n- Kịch bản dẫn truyện thô"]
    end

    %% Trạm 2: Logic
    FrameData --> Logic[Trạm 2: Logic - logic_agent.py]
    subgraph Station2 [Trạm 2: Logic Agent - Xử lý logic]
        Logic --> LogicCall[Gọi LLM API]
        LogicCall -->|Output| LogicData["- Xác nhận / sửa tên nhân vật\n- Gắn tag nhân vật\n- Phát hiện conflict logic"]
    end

    %% Trạm 3: Writer
    LogicData --> Writer[Trạm 3: Writer - writer_agent.py]
    subgraph Station3 [Trạm 3: Writer Agent - Viết kịch bản]
        Writer --> WriterCall[Gọi LLM API theo cụm]
        WriterCall -->|Output| Script["- Viết lời thoại / narration\n- Tối ưu mạch kể"]
    end

    %% Trạm 4: QC
    Script --> QC[Trạm 4: QC - qc_repair_agent.py]
    subgraph Station4 [Trạm 4: QC Repair Agent - Kiểm tra chất lượng]
        QC --> QCCall[Gọi LLM API]
        QCCall -->|Output| QCTest["- Kiểm tra nhất quán\n- Phát hiện lỗi"]
    end

    %% Trạm 5: Repair (conditional)
    QCTest --> Repair{Cần sửa?}
    Repair -->|Có| RepairAgent[Trạm 5: Repair - qc_repair_agent.py]
    subgraph Station5 [Trạm 5: Repair Agent - Sửa lỗi]
        RepairAgent --> RepairCall[Gọi LLM API]
        RepairCall --> Repaired["- Sửa lỗi theo QC report"]
    end
    Repair -->|Không| SaveState

    Repaired --> SaveState[Tự động lưu trạng thái Project: ProjectStateManager]
    SaveState --> Finish([Hoàn tất Pipeline])
```

---

## 5. Luồng Xuất Video (Video Rendering Flow)

Quy trình tạo file video cuối cùng từ kịch bản, âm thanh và hình ảnh:

```mermaid
graph TD
    Start([Yêu cầu Xuất Video]) --> CheckAudio{Kiểm tra Âm thanh?}
    
    %% Kiểm tra âm thanh
    CheckAudio -->|Thiếu / Sai lệch text| AudioPopup[Hiển thị Popup lựa chọn]
    AudioPopup -->|Người dùng đồng ý| TTS[Tạo âm thanh: TtsService]
    CheckAudio -->|Đầy đủ & Khớp| RenderJob[Tạo Job Xuất Video]
    TTS --> RenderJob
    
    %% Tiến trình render
    subgraph VideoRender [Tiến trình Render Video]
        RenderJob --> FrameRender[Render từng Frame thành clip ngắn: FFmpeg]
        FrameRender --> Concat[Ghép nối tiếp các clip bằng FFmpeg Concat]
    end
    
    Concat --> Finish([Hoàn thành Video])
```

---

## Chỉ Dẫn Dành Cho AI Coding Assistants

1. **Khởi đầu phiên**: Luôn đọc file này kết hợp với [CLAUDE.md](file:///d:/MK%20Studio%20v1%20-%20Copy/CLAUDE.md) và [AGENTS.md](file:///d:/MK%20Studio%20v1%20-%20Copy/AGENTS.md) để định hình dự án.
2. **Khi sửa đổi luồng sự kiện**: Hãy chú ý `EventHub` ở Python và `useEventStream` ở React. Đây là kênh giao tiếp thời gian thực chính (SSE).
3. **Khi tương tác với file hệ thống**: Tuyệt đối không gọi trực tiếp các API của Electron ở React Renderer. Hãy kiểm tra và đăng ký qua Bridge tại `preload.ts` và `client.ts`.
