# Task Execution Checklist Plan

> Current guidance: tài liệu này mô tả quy trình làm việc thực dụng cho các session refactor / feature / bugfix trong repo hiện tại. Dùng như playbook ngắn để đi từ checklist -> thực hiện -> test -> báo cáo.

## Goal

Chuẩn hóa cách làm việc cho các thay đổi không quá nhỏ trong repo này để giảm sót việc, giảm regression, và giúp báo cáo kết quả rõ ràng sau mỗi đợt làm.

## Chosen Direction

Dùng quy trình 4 pha ngắn, lặp lại được:

1. tạo checklist / task / todo rõ scope
2. thực hiện theo từng lát cắt nhỏ
3. test theo đúng phạm vi thay đổi
4. báo cáo kết quả, rủi ro còn lại, và bước tiếp theo

Quy trình này ưu tiên:

- scope nhỏ, chốt xong từng bước
- test gần với phần vừa sửa
- không trộn quá nhiều mục tiêu trong một lượt
- luôn để lại báo cáo ngắn, đọc được ngay

## Standard Workflow

### 1. Chuẩn bị checklist

Trước khi sửa code, luôn chốt checklist ngắn theo đúng phạm vi đang làm.

Checklist nên trả lời đủ 4 câu:

- đang sửa gì
- sửa ở đâu
- khi nào coi là xong
- sẽ test bằng gì

Mẫu checklist:

```md
## Checklist

- [ ] Xác định file / module bị ảnh hưởng
- [ ] Chốt scope của lượt sửa
- [ ] Thực hiện thay đổi nhỏ nhất đúng mục tiêu
- [ ] Chạy test / build phù hợp
- [ ] Ghi lại kết quả và rủi ro còn lại
```

### 2. Chuyển checklist thành task / todo

Nếu công việc có nhiều bước, tách thành task cụ thể thay vì giữ một mục lớn mơ hồ.

Task tốt nên:

- có động từ rõ ràng
- gắn với file hoặc responsibility cụ thể
- hoàn thành độc lập được

Ví dụ tốt:

- tách helper AI settings khỏi `EditorWorkspacePage.tsx`
- tách autosave logic thành hook riêng
- chạy `npm run desktop:build` để kiểm tra editor sau refactor

Ví dụ không tốt:

- refactor editor
- sửa runtime
- test lại app

### 3. Thực hiện theo lát cắt nhỏ

Khi bắt đầu thực hiện, mỗi lượt chỉ nên có một mục `in_progress`.

Thứ tự ưu tiên khi làm:

1. move / extract code trước
2. giữ nguyên behavior nếu có thể
3. chỉ dọn tiếp sau khi build/test qua

Nguyên tắc thực hiện:

- không refactor nhiều responsibility trong cùng một bước nếu chưa cần
- không đổi API nội bộ và behavior cùng lúc nếu tránh được
- ưu tiên `move first, verify, then simplify`
- nếu file đang rất lớn, tách pure helpers và state logic trước, JSX / orchestration sau

## Execution Template

Có thể dùng mẫu này cho mỗi đợt làm:

```md
## Tasks

- [ ] Đọc lại file / flow liên quan
- [ ] Tách hoặc sửa phần A
- [ ] Cập nhật call sites
- [ ] Chạy verify gần nhất
- [ ] Rà lại diff và ghi báo cáo
```

## Testing Rules

Không test chung chung. Test phải bám đúng loại thay đổi.

### Nếu sửa backend Python

Ưu tiên chuỗi kiểm tra chuẩn của repo:

```bash
python -m isort app_backend tests
python -m black app_backend tests
python -m flake8 app_backend tests
python -m mypy app_backend
python -m pytest tests -q
```

Khi đang lặp nhanh, có thể chạy subset trước:

```bash
python -m pytest tests/test_jobs.py -v
python -m pytest tests -k cancel -v
```

### Nếu sửa frontend / Electron

Chạy trong `app_desktop/`:

```bash
npm run desktop:build
```

Nếu đang sửa renderer-only và chỉ cần check compile nhanh:

```bash
npm run renderer:build
npm run electron:build
```

### Nếu sửa flow lớn hoặc boundary frontend-backend

Ít nhất cần:

- build desktop nếu đụng UI / Electron
- pytest subset hoặc full nếu đụng backend contract
- manual smoke check cho flow vừa đổi

### Manual Smoke Checklist

Nếu thay đổi chạm workflow người dùng, thêm một checklist manual ngắn:

```md
## Manual Smoke

- [ ] Mở app / màn hình liên quan không lỗi
- [ ] Thao tác chính của flow vẫn chạy
- [ ] Trạng thái loading / error / success vẫn đúng
- [ ] Không có regression rõ ràng ở luồng cũ
```

## Reporting Format

Sau khi xong mỗi lượt, báo cáo nên ngắn nhưng đủ ý.

Report tốt nên có 4 phần:

1. đã làm gì
2. đã test gì
3. kết quả ra sao
4. còn rủi ro hoặc bước tiếp theo nào

Mẫu báo cáo:

```md
## Report

### Done
- Đã tách ...
- Đã cập nhật ...

### Verification
- Đã chạy `...`
- Đã smoke test `...`

### Result
- Build / test pass
- Hành vi chính vẫn giữ nguyên

### Remaining Risks
- ...

### Next Step
- ...
```

## Definition Of Done

Một task chỉ được coi là xong khi đủ cả 3 điều kiện:

1. code hoặc tài liệu đã được cập nhật đúng scope
2. đã có verify phù hợp với phạm vi thay đổi
3. đã có báo cáo ngắn nêu rõ kết quả

Nếu chưa test, chưa được coi là done.
Nếu test fail nhưng chưa xử lý xong, task vẫn là `in_progress` hoặc phải tách task follow-up rõ ràng.

## Recommended Use In This Repo

### Refactor file lớn

Áp dụng chuỗi sau:

1. tạo checklist theo seam / responsibility
2. tách helper hoặc hook / module trước
3. build hoặc pytest ngay sau mỗi lát cắt
4. chỉ tiếp tục lát cắt tiếp theo khi bước trước đã ổn

Ví dụ:

- tách `editorTypes.ts`
- build desktop
- tách `useFrameAutosave.ts`
- build desktop
- tách `usePipelineJobs.ts`
- build desktop

### Bugfix

Áp dụng chuỗi sau:

1. mô tả bug và cách reproduce
2. thêm hoặc chọn test gần nhất có thể
3. sửa tối thiểu
4. chạy test liên quan
5. báo cáo root cause và fix

### Feature nhỏ

Áp dụng chuỗi sau:

1. chốt scope nhỏ
2. tạo task theo UI / backend / wiring nếu cần
3. implement theo thứ tự ít rủi ro nhất
4. build/test
5. báo cáo behavior mới

## Anti-Patterns To Avoid

- một todo quá lớn như `refactor editor`
- sửa nhiều vùng không liên quan trong cùng một lượt mà không có checklist
- nói `đã test` nhưng không ghi rõ test gì
- dừng ở mức code xong nhưng chưa verify
- báo cáo chỉ có `done` mà không nêu rủi ro còn lại

## Ready-To-Use Session Template

```md
## Checklist
- [ ] Xác định scope
- [ ] Tách task cụ thể
- [ ] Thực hiện từng task
- [ ] Chạy verify phù hợp
- [ ] Viết báo cáo ngắn

## Tasks
- [ ] Task 1
- [ ] Task 2
- [ ] Task 3

## Verification
- [ ] Command / test 1
- [ ] Command / test 2
- [ ] Manual smoke

## Report
- Done:
- Verified:
- Result:
- Remaining risks:
- Next step:
```
