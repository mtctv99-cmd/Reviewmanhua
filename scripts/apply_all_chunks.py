import json
import os
import shutil
from polish_scenes import polish_text

MK_PATH = r'G:\My Drive\1.Manhua\5.Nghịch Đồ Này Mới Không Phải Là Thánh Tử!\project\full Nghịch Đồ Này Mới Không Phải Là Thánh Tử! 1-200.mk'
BAK_PATH = MK_PATH + '.bak'
TMP_PATH = MK_PATH + '.tmp'

def run():
    print('Checking backup file exists...')
    if not os.path.exists(BAK_PATH):
        print(f'Creating backup at {BAK_PATH}...')
        shutil.copy2(MK_PATH, BAK_PATH)
    else:
        print(f'Backup already exists ({os.path.getsize(BAK_PATH)} bytes).')

    with open(MK_PATH, 'r', encoding='utf-8') as f:
        data = json.load(f)

    scenes = data['chapters'][0]['scenes']
    total_scenes = len(scenes)
    print(f'Loaded project with {total_scenes} scenes.')

    # Batch 1: 0 .. 2500
    b1_modified = 0
    for i in range(0, min(2500, total_scenes)):
        orig = scenes[i].get('narration_text', '')
        new_t = polish_text(orig)
        if new_t != orig:
            scenes[i]['narration_text'] = new_t
            b1_modified += 1
    print(f'=== ĐỢT 1 (Scene 0 -> 2500) ===')
    print(f'Modified: {b1_modified}/2500 ({b1_modified*100/2500:.1f}%)')

    # Batch 2: 2500 .. 5500
    b2_modified = 0
    for i in range(2500, min(5500, total_scenes)):
        orig = scenes[i].get('narration_text', '')
        new_t = polish_text(orig)
        if new_t != orig:
            scenes[i]['narration_text'] = new_t
            b2_modified += 1
    print(f'=== ĐỢT 2 (Scene 2501 -> 5500) ===')
    print(f'Modified: {b2_modified}/3000 ({b2_modified*100/3000:.1f}%)')

    # Batch 3: 5500 .. end
    b3_modified = 0
    for i in range(5500, total_scenes):
        orig = scenes[i].get('narration_text', '')
        new_t = polish_text(orig)
        if new_t != orig:
            scenes[i]['narration_text'] = new_t
            b3_modified += 1
    rem_count = total_scenes - 5500
    print(f'=== ĐỢT 3 (Scene 5501 -> {total_scenes}) ===')
    print(f'Modified: {b3_modified}/{rem_count} ({b3_modified*100/rem_count:.1f}%)')

    total_modified = b1_modified + b2_modified + b3_modified
    print(f'\nTotal modified across project: {total_modified}/{total_scenes} ({total_modified*100/total_scenes:.1f}%)')

    print('\nWriting to temporary file...')
    with open(TMP_PATH, 'w', encoding='utf-8') as f:
        json.dump(data, f, ensure_ascii=False, indent=2)

    # Verification
    print('Verifying temporary file integrity...')
    with open(TMP_PATH, 'r', encoding='utf-8') as f:
        verify_data = json.load(f)
    v_scenes = verify_data['chapters'][0]['scenes']
    assert len(v_scenes) == total_scenes, f'Scene count mismatch: {len(v_scenes)} vs {total_scenes}'

    tmp_size = os.path.getsize(TMP_PATH)
    print(f'Verified temporary file! Size: {tmp_size} bytes, Scenes: {len(v_scenes)}')

    print(f'Replacing {MK_PATH} with updated project...')
    os.replace(TMP_PATH, MK_PATH)
    print('SUCCESS! Project file updated safely.')

if __name__ == '__main__':
    run()
