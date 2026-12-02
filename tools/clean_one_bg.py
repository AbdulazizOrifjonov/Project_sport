import sys
import os
from io import BytesIO
from PIL import Image
from rembg import remove, new_session


def main():
    if len(sys.argv) < 3:
        sys.exit(1)
    src_path = sys.argv[1]
    dst_path = sys.argv[2]
    if not os.path.exists(src_path):
        sys.exit(1)

    with open(src_path, 'rb') as f:
        raw_bytes = f.read()

    session = new_session('u2net')
    inp = Image.open(BytesIO(raw_bytes)).convert('RGBA')
    cutout = remove(inp, session=session)
    bbox = cutout.getbbox()
    if bbox:
        cutout = cutout.crop(bbox)

    canvas_size = 1024
    max_obj = int(canvas_size * 0.82)
    cw, ch = cutout.size
    if cw > 0 and ch > 0:
        scale = min(max_obj / cw, max_obj / ch)
        nw = max(1, int(cw * scale))
        nh = max(1, int(ch * scale))
        cutout = cutout.resize((nw, nh), Image.Resampling.LANCZOS)

    canvas = Image.new('RGBA', (canvas_size, canvas_size), (255, 255, 255, 255))
    ox = (canvas_size - cutout.width) // 2
    oy = (canvas_size - cutout.height) // 2
    canvas.paste(cutout, (ox, oy), cutout)
    canvas.convert('RGB').save(dst_path, 'JPEG', quality=92)
    print(dst_path)


if __name__ == '__main__':
    main()
