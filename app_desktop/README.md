# MK Studio Electron Rewrite

Ban rewrite nay giu Python backend va doi desktop shell sang `Electron + React`.

## Yeu cau

- Python 3.11+
- Node.js 20+
- `npm`

## Cai dependency

Chay o root repo:

```powershell
.\install_rewrite_deps.bat
```

## Chay dev

```powershell
.\run_rewrite_dev.bat
```

Script nay se:

- build Electron main/preload
- mo Vite renderer o `http://127.0.0.1:5173`
- mo Electron app
- Electron tu spawn Python backend local
- neu repo co `venv\Scripts\python.exe` thi script se uu tien dung interpreter do

## Build va chay ban desktop

```powershell
.\build_rewrite.bat
.\run_rewrite_prod.bat
```

## Xem nhanh UI khong can build

```powershell
.\preview_rewrite.bat
```

Preview nay chi de xem layout `Start Screen` va `Edit Screen`, khong phai runtime Electron day du.
