import os
import re
import json
from io import BytesIO
from urllib.request import Request, urlopen
from PIL import Image
from rembg import remove, new_session

ROOT_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
FRONTEND_DIR = os.path.join(ROOT_DIR, 'frontend')
UPLOADS_DIR = os.path.join(FRONTEND_DIR, 'public', 'uploads')
ENV_PATH = os.path.join(FRONTEND_DIR, '.env')


def load_env():
    env = {}
    with open(ENV_PATH, 'r', encoding='utf-8') as f:
        for line in f:
            line = line.strip()
            if '=' in line and not line.startswith('#'):
                k, v = line.split('=', 1)
                env[k.strip()] = v.strip().strip('"').strip("'")
    return env


def is_border_white(img: Image.Image) -> bool:
    rgb = img.convert('RGB')
    w, h = rgb.size
    px = rgb.load()
    samples = []
    step_x = max(1, w // 25)
    step_y = max(1, h // 25)
    for x in range(0, w, step_x):
        samples.append(px[x, 0])
        samples.append(px[x, h - 1])
    for y in range(0, h, step_y):
        samples.append(px[0, y])
        samples.append(px[w - 1, y])
    white_count = sum(1 for (r, g, b) in samples if r >= 240 and g >= 240 and b >= 240)
    return (white_count / max(1, len(samples))) >= 0.85


def make_studio_white(img_bytes: bytes, session) -> Image.Image:
    inp = Image.open(BytesIO(img_bytes)).convert('RGBA')
    cutout = remove(inp, session=session)
    bbox = cutout.getbbox()
    if bbox:
        cutout = cutout.crop(bbox)

    # Fit inside 1024x1024 square pure white canvas with 10% margin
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
    return canvas.convert('RGB')


def supabase_request(url, key, method='GET', body=None):
    headers = {
        'apikey': key,
        'Authorization': f'Bearer {key}',
        'Content-Type': 'application/json',
        'Prefer': 'return=minimal',
    }
    data = json.dumps(body).encode('utf-8') if body is not None else None
    req = Request(url, data=data, headers=headers, method=method)
    with urlopen(req, timeout=30) as resp:
        raw = resp.read().decode('utf-8')
        return json.loads(raw) if raw else None


def main():
    env = load_env()
    sb_url = env['VITE_SUPABASE_URL'].rstrip('/')
    sb_key = env['VITE_SUPABASE_ANON_KEY']

    products = supabase_request(f'{sb_url}/rest/v1/products?select=id,title,images', sb_key)
    print(f'Checking {len(products)} products...')

    session = new_session('u2net')
    updated = 0
    skipped = 0

    for p in products:
        imgs = p.get('images') or []
        if not imgs:
            continue
        first = imgs[0]
        if not isinstance(first, str) or not first.startswith('/uploads/'):
            skipped += 1
            continue
        if '-studio.' in first or '-bgclean.' in first:
            skipped += 1
            continue

        rel_name = first.replace('/uploads/', '')
        abs_path = os.path.join(UPLOADS_DIR, rel_name)
        if not os.path.exists(abs_path):
            print(f'MISSING: {abs_path}')
            continue

        try:
            with Image.open(abs_path) as im:
                if is_border_white(im):
                    skipped += 1
                    continue
        except Exception as e:
            print(f'OPEN ERR {rel_name}: {e}')
            continue

        print(f'Cleaning background: {rel_name} ({p["id"]})')
        with open(abs_path, 'rb') as f:
            raw_bytes = f.read()

        out_img = make_studio_white(raw_bytes, session)
        stem = re.sub(r'\.(jpe?g|png|webp)$', '', rel_name, flags=re.I)
        out_name = f'{stem}-bgclean.jpg'
        out_path = os.path.join(UPLOADS_DIR, out_name)
        out_img.save(out_path, 'JPEG', quality=92)

        new_imgs = [f'/uploads/{out_name}'] + imgs[1:]
        supabase_request(
            f'{sb_url}/rest/v1/products?id=eq.{p["id"]}',
            sb_key,
            method='PATCH',
            body={'images': new_imgs},
        )
        updated += 1

    print(f'DONE! Cleaned={updated}, AlreadyWhite/Skipped={skipped}')


if __name__ == '__main__':
    main()
