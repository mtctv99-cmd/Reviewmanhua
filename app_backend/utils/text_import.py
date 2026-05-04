def parse_srt_to_text_blocks(srt_content: str) -> list[str]:
    blocks: list[str] = []
    current_block: list[str] = []

    for line in srt_content.splitlines():
        line = line.strip()
        if not line:
            if current_block:
                blocks.append(" ".join(current_block))
                current_block = []
            continue
        if line.isdigit() or "-->" in line:
            continue
        current_block.append(line)

    if current_block:
        blocks.append(" ".join(current_block))

    return blocks


def split_txt_to_paragraphs(txt_content: str) -> list[str]:
    paragraphs: list[str] = []
    current_paragraph: list[str] = []

    for line in txt_content.splitlines():
        line = line.strip()
        if not line:
            if current_paragraph:
                paragraphs.append(" ".join(current_paragraph))
                current_paragraph = []
            continue
        current_paragraph.append(line)

    if current_paragraph:
        paragraphs.append(" ".join(current_paragraph))

    return paragraphs
