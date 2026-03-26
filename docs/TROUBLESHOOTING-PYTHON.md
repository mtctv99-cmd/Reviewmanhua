# 🔧 Troubleshooting Guide - Python Environment Issues

**Issue Date:** 2026-03-26
**Error:** Python was not found

---

## ❌ Error Description

```
Stop hook error: Failed with non-blocking status code:
Python was not found; run without arguments to install from
the Microsoft Store, or disable this shortcut from Settings >
Apps > Advanced app settings > App execution aliases.
```

---

## 🔍 Root Cause

Windows có Python alias trong App Execution Aliases trỏ đến Microsoft Store, nhưng Python thực tế chưa được cài đặt hoặc không có trong PATH.

---

## ✅ Solutions

### Solution 1: Disable Microsoft Store Python Alias (Recommended)

1. **Mở Settings:**
   - Press `Win + I`
   - Hoặc search "Settings"

2. **Navigate to App Execution Aliases:**
   ```
   Settings → Apps → Advanced app settings → App execution aliases
   ```

3. **Disable Python aliases:**
   - Tìm `python.exe` → Toggle OFF
   - Tìm `python3.exe` → Toggle OFF

4. **Verify:**
   ```bash
   # Should show error or actual Python path
   where python
   ```

---

### Solution 2: Install Python Properly

1. **Download Python:**
   - Visit: https://www.python.org/downloads/
   - Download Python 3.11 or later

2. **Install with PATH:**
   - ✅ Check "Add Python to PATH"
   - ✅ Check "Install for all users" (optional)
   - Click "Install Now"

3. **Verify installation:**
   ```bash
   python --version
   # Should show: Python 3.11.x or later
   ```

4. **Verify pip:**
   ```bash
   pip --version
   # Should show pip version
   ```

---

### Solution 3: Use Virtual Environment (Best Practice)

1. **Create virtual environment:**
   ```bash
   # Navigate to project
   cd "G:\My Drive\Review\MK Studio v1"

   # Create venv
   python -m venv venv
   ```

2. **Activate virtual environment:**
   ```bash
   # Windows
   .\venv\Scripts\activate

   # You should see (venv) in prompt
   ```

3. **Install dependencies:**
   ```bash
   pip install -r requirements.txt
   pip install -r requirements-dev.txt
   ```

4. **Verify:**
   ```bash
   which python
   # Should show: .../venv/Scripts/python.exe
   ```

---

### Solution 4: Fix PATH Environment Variable

1. **Open Environment Variables:**
   - Press `Win + R`
   - Type: `sysdm.cpl`
   - Click "Environment Variables"

2. **Add Python to PATH:**
   - Under "User variables" or "System variables"
   - Select "Path"
   - Click "Edit"
   - Click "New"
   - Add Python paths:
     ```
     C:\Users\<YourUsername>\AppData\Local\Programs\Python\Python311
     C:\Users\<YourUsername>\AppData\Local\Programs\Python\Python311\Scripts
     ```

3. **Apply and restart:**
   - Click OK on all dialogs
   - Restart terminal/IDE
   - Verify: `python --version`

---

## 🚀 Quick Fix for MK Studio v1

### Option A: Use run.bat (Recommended)

The `run.bat` script already handles Python detection:

```bash
# Just run this
run.bat

# Or for dev mode
run.bat dev
```

The script will:
- ✅ Check for venv/virtualenv
- ✅ Fall back to system Python
- ✅ Show clear error if Python not found

### Option B: Manual Setup

```bash
# 1. Create virtual environment
python -m venv venv

# 2. Activate
.\venv\Scripts\activate

# 3. Install dependencies
pip install -r requirements.txt

# 4. Run backend
python app_backend/server_entry.py

# 5. In another terminal, run frontend
cd app_desktop
npm run desktop:dev
```

---

## 🔍 Verification Steps

### Check Python Installation

```bash
# Check Python
python --version
# Expected: Python 3.11.x or later

# Check pip
pip --version
# Expected: pip 23.x or later

# Check Python path
where python
# Expected: C:\...\Python311\python.exe
```

### Check Virtual Environment

```bash
# Navigate to project
cd "G:\My Drive\Review\MK Studio v1"

# Check if venv exists
dir venv
# Should show Scripts, Lib, etc.

# Activate venv
.\venv\Scripts\activate

# Check Python in venv
which python
# Expected: .../venv/Scripts/python.exe
```

### Check Dependencies

```bash
# Activate venv first
.\venv\Scripts\activate

# Check installed packages
pip list

# Should include:
# - fastapi
# - uvicorn
# - PyQt5
# - requests
# - pillow
# - etc.
```

---

## 🐛 Common Issues

### Issue 1: "python is not recognized"

**Cause:** Python not in PATH

**Fix:**
```bash
# Option 1: Use full path
C:\Users\<YourUsername>\AppData\Local\Programs\Python\Python311\python.exe --version

# Option 2: Add to PATH (see Solution 4 above)

# Option 3: Use py launcher
py --version
py -m pip --version
```

### Issue 2: "No module named 'fastapi'"

**Cause:** Dependencies not installed

**Fix:**
```bash
# Activate venv
.\venv\Scripts\activate

# Install dependencies
pip install -r requirements.txt

# Verify
pip show fastapi
```

### Issue 3: "Access denied" when creating venv

**Cause:** Insufficient permissions

**Fix:**
```bash
# Run terminal as Administrator
# Right-click Command Prompt/PowerShell → Run as administrator

# Then create venv
python -m venv venv
```

### Issue 4: Multiple Python versions

**Cause:** Multiple Python installations

**Fix:**
```bash
# Use py launcher to select version
py -3.11 --version
py -3.11 -m venv venv

# Or specify full path
C:\Python311\python.exe -m venv venv
```

---

## 📋 Checklist

### Initial Setup
- [ ] Python 3.11+ installed
- [ ] Python in PATH
- [ ] pip working
- [ ] Virtual environment created
- [ ] Dependencies installed
- [ ] Backend runs successfully
- [ ] Frontend runs successfully

### Troubleshooting
- [ ] Disabled Microsoft Store Python alias
- [ ] Verified Python path
- [ ] Checked virtual environment
- [ ] Reinstalled dependencies if needed
- [ ] Restarted terminal/IDE
- [ ] Tested run.bat

---

## 🆘 Still Having Issues?

### Check System Info

```bash
# Windows version
winver

# Python installations
where python
py --list

# Environment variables
echo %PATH%

# Virtual environment
.\venv\Scripts\activate
python -c "import sys; print(sys.executable)"
```

### Get Help

1. **Check documentation:**
   - Python: https://docs.python.org/3/
   - Virtual environments: https://docs.python.org/3/library/venv.html

2. **Project documentation:**
   - README.md
   - CLAUDE.md
   - docs/quick-wins.md

3. **Contact:**
   - Open GitHub Issue
   - Team chat
   - Email: (add team email)

---

## 📝 Prevention

### Best Practices

1. **Always use virtual environments:**
   ```bash
   python -m venv venv
   .\venv\Scripts\activate
   ```

2. **Keep requirements.txt updated:**
   ```bash
   pip freeze > requirements.txt
   ```

3. **Document Python version:**
   ```bash
   # In README.md or .python-version
   3.11.8
   ```

4. **Use run.bat for consistency:**
   ```bash
   # Instead of manual commands
   run.bat dev
   ```

---

## ✅ Success Criteria

After following this guide, you should be able to:

- ✅ Run `python --version` successfully
- ✅ Run `pip --version` successfully
- ✅ Create virtual environments
- ✅ Install dependencies
- ✅ Run backend: `python app_backend/server_entry.py`
- ✅ Run frontend: `cd app_desktop && npm run desktop:dev`
- ✅ Use `run.bat` without errors

---

**Last Updated:** 2026-03-26
**Status:** Ready for use
**Tested on:** Windows 11

**Good luck! 🚀**
