import os
import re
import json
from io import BytesIO
from urllib.request import Request, urlopen
from PIL import Image, ImageEnhance, ImageChops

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


def get_object_bbox(img: Image.Image):
    rgb = img.convert('RGB')
    bg = Image.new('RGB', rgb.size, (255, 255, 255))
    diff = ImageChops.difference(rgb, bg)
    # Threshold non-white pixels
    gray = diff.convert('L').point(lambda x: 255 if x > 14 else 0)
    bbox = gray.getbbox()
    return bbox if bbox else (0, 0, rgb.width, rgb.height)


def place_on_white_square(crop_img: Image.Image, canvas_size=1024, fill_ratio=0.86) -> Image.Image:
    cw, ch = crop_img.size
    if cw <= 0 or ch <= 0:
        return Image.new('RGB', (canvas_size, canvas_size), (255, 255, 255))
    max_dim = int(canvas_size * fill_ratio)
    scale = min(max_dim / cw, max_dim / ch)
    nw = max(1, int(cw * scale))
    nh = max(1, int(ch * scale))
    resized = crop_img.resize((nw, nh), Image.Resampling.LANCZOS)
    resized = ImageEnhance.Sharpness(resized).enhance(1.12)
    canvas = Image.new('RGB', (canvas_size, canvas_size), (255, 255, 255))
    ox = (canvas_size - nw) // 2
    oy = (canvas_size - nh) // 2
    canvas.paste(resized, (ox, oy))
    return canvas


def make_extra_views(src_img: Image.Image):
    rgb = src_img.convert('RGB')
    x0, y0, x1, y1 = get_object_bbox(rgb)
    obj = rgb.crop((x0, y0, x1, y1))
    ow, oh = obj.size

    # View 2: Upper / main-detail close-up (top 62% of object)
    if oh >= ow * 1.15:
        v2_crop = obj.crop((0, 0, ow, max(1, int(oh * 0.62))))
    else:
        # Wide object -> left-center 68% detail
        v2_crop = obj.crop((0, 0, max(1, int(ow * 0.68)), oh))
    v2 = place_on_white_square(v2_crop, 1024, 0.88)

    # View 3: Lower / base / handle-detail close-up (bottom 62% or right-center 68%)
    if oh >= ow * 1.15:
        v3_crop = obj.crop((0, max(0, int(oh * 0.38)), ow, oh))
    else:
        v3_crop = obj.crop((max(0, int(ow * 0.32)), 0, ow, oh))
    v3 = place_on_white_square(v3_crop, 1024, 0.88)

    # View 4: Center / material & texture macro zoom (middle 58% x 58%)
    cx0, cy0 = int(ow * 0.16), int(oh * 0.18)
    cx1, cy1 = max(cx0 + 1, int(ow * 0.84)), max(cy0 + 1, int(oh * 0.82))
    v4_crop = obj.crop((cx0, cy0, cx1, cy1))
    v4 = place_on_white_square(v4_crop, 1024, 0.90)

    return v2, v3, v4


def is_valid_local_or_http(img_url: str) -> bool:
    if not isinstance(img_url, str) or not img_url.strip():
        return False
    if img_url.startswith('/uploads/'):
        rel = img_url.replace('/uploads/', '')
        return os.path.exists(os.path.join(UPLOADS_DIR, rel))
    return img_url.startswith('http')


def main():
    env = load_env()
    sb_url = env['VITE_SUPABASE_URL'].rstrip('/')
    sb_key = env['VITE_SUPABASE_ANON_KEY']

    products = supabase_request(f'{sb_url}/rest/v1/products?select=id,images', sb_key)
    print(f'Total products: {len(products)}')

    updated = 0
    for p in products:
        raw_imgs = list(p.get('images') or [])
        imgs = [u for u in raw_imgs if is_valid_local_or_http(u)]
        had_broken = len(imgs) != len(raw_imgs)
        if len(imgs) >= 4 and not had_broken:
            continue
        if not imgs:
            continue

        first = imgs[0]
        src_img = None
        stem = re.sub(r'[^a-zA-Z0-9_-]', '_', p['id'])[:45]

        if isinstance(first, str) and first.startswith('/uploads/'):
            rel = first.replace('/uploads/', '')
            abs_p = os.path.join(UPLOADS_DIR, rel)
            if os.path.exists(abs_p):
                src_img = Image.open(abs_p)
                stem = re.sub(r'\.(jpe?g|png|webp)$', '', rel, flags=re.I)
        elif isinstance(first, str) and first.startswith('http'):
            try:
                req = Request(first, headers={'User-Agent': 'Mozilla/5.0'})
                with urlopen(req, timeout=20) as r:
                    src_img = Image.open(BytesIO(r.read()))
            except Exception as e:
                print('Download err:', first, e)

        if src_img is None:
            print('Skip missing image for:', p['id'], first)
            continue

        v2_img, v3_img, v4_img = make_extra_views(src_img)
        v2_name = f'{stem}-v2.jpg'
        v3_name = f'{stem}-v3.jpg'
        v4_name = f'{stem}-v4.jpg'
        v2_img.save(os.path.join(UPLOADS_DIR, v2_name), 'JPEG', quality=92)
        v3_img.save(os.path.join(UPLOADS_DIR, v3_name), 'JPEG', quality=92)
        v4_img.save(os.path.join(UPLOADS_DIR, v4_name), 'JPEG', quality=92)

        new_imgs = list(imgs)
        for cand in [f'/uploads/{v2_name}', f'/uploads/{v3_name}', f'/uploads/{v4_name}']:
            if len(new_imgs) >= 4:
                break
            if cand not in new_imgs:
                new_imgs.append(cand)

        supabase_request(
            f'{sb_url}/rest/v1/products?id=eq.{p["id"]}',
            sb_key,
            method='PATCH',
            body={'images': new_imgs},
        )
        updated += 1

    print(f'DONE! Updated {updated} products to >= 4 valid studio views.')


if __name__ == '__main__':
    main()
