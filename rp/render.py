"""Turn the cue sheet into a slideshow video: each [CUT]/[CARD] holds its image
until the next one, with a slow push (zoompan). STAMP and OVERLAY composite onto the current picture.
Also writes an .srt of the dialogue."""
import os, subprocess, textwrap
from PIL import Image, ImageDraw, ImageFont
from .mix import ffmpeg, find_asset

W, H, FPS = 1280, 720, 25
_FONT_DIRS = ['/usr/share/fonts/truetype/dejavu', 'C:/Windows/Fonts', '/Library/Fonts', '/System/Library/Fonts']
_BOLD_NAMES = ['DejaVuSerif-Bold.ttf', 'georgiab.ttf', 'Georgia Bold.ttf', 'timesbd.ttf']
_MONO_NAMES = ['DejaVuSansMono.ttf', 'consola.ttf', 'cour.ttf', 'Menlo.ttc', 'Courier New.ttf']


def _find_font(names):
    for d in _FONT_DIRS:
        for n in names:
            p = os.path.join(d, n)
            if os.path.exists(p):
                return p
    return ''


FONT_BOLD = _find_font(_BOLD_NAMES)
FONT_MONO = _find_font(_MONO_NAMES)


def _font(path, size):
    try:
        return ImageFont.truetype(path, size)
    except Exception:
        try:
            return ImageFont.load_default(size)
        except TypeError:
            return ImageFont.load_default()


def render_card(text, path):
    img = Image.new('RGB', (W, H), (14, 18, 26))
    d = ImageDraw.Draw(img)
    d.rectangle([40, 40, W - 40, H - 40], outline=(226, 103, 60), width=4)
    f = _font(FONT_MONO, 44)
    lines = textwrap.wrap(text, 34)
    y = H / 2 - (len(lines) * 56) / 2
    for ln in lines:
        w = d.textlength(ln, font=f)
        d.text(((W - w) / 2, y), ln, font=f, fill=(231, 226, 214))
        y += 56
    img.save(path)


def _fit(img):
    img = img.convert('RGB')
    return img.resize((W, H)) if img.size != (W, H) else img


def render_stamp(base_img, text, path):
    """Overlay `text` on a copy of base_img: a translucent band across the lower third, cream text, orange rule."""
    img = _fit(Image.open(base_img))
    band = Image.new('RGBA', (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(band)
    f = _font(FONT_MONO, 36)
    lines = textwrap.wrap(text, 48)
    bh = len(lines) * 46 + 60
    top = H - bh - 60
    d.rectangle([0, top, W, top + bh], fill=(14, 18, 26, 205))
    d.rectangle([80, top, W - 80, top + 3], fill=(226, 103, 60, 255))
    y = top + 30
    for ln in lines:
        w = d.textlength(ln, font=f)
        d.text(((W - w) / 2, y), ln, font=f, fill=(231, 226, 214, 255))
        y += 46
    Image.alpha_composite(img.convert('RGBA'), band).convert('RGB').save(path)


def render_overlay(base_img, overlay_png, path):
    """Composite a transparent PNG (shots/overlays/<name>.png) onto a copy of base_img, scaled to frame."""
    img = _fit(Image.open(base_img)).convert('RGBA')
    ov = Image.open(overlay_png).convert('RGBA')
    if ov.size != (W, H):
        ov = ov.resize((W, H))
    Image.alpha_composite(img, ov).convert('RGB').save(path)


def _shot_prompt(project, name):
    """The shot's own prompt from shots/shots.yaml (no style/set text), so a placeholder says what the picture will be."""
    try:
        import yaml
        d = yaml.safe_load(open(os.path.join(project, 'shots', 'shots.yaml'), encoding='utf-8')) or {}
        e = (d.get('shots') or {}).get(name)
        e = e if isinstance(e, dict) else {'prompt': e}
        return ' '.join(str(e.get('prompt') or '').split())
    except Exception:
        return ''


def render_placeholder(name, path, project=None):
    img = Image.new('RGB', (W, H), (27, 37, 50))
    d = ImageDraw.Draw(img)
    d.text((60, 70), 'MISSING SHOT', font=_font(FONT_BOLD, 40), fill=(226, 103, 60))
    d.text((60, 130), f'shots/{name}.png', font=_font(FONT_MONO, 30), fill=(185, 180, 168))
    prompt = _shot_prompt(project, name) if project else ''
    if prompt:
        f = _font(FONT_MONO, 22)
        y = 200
        for ln in textwrap.wrap(prompt, 88)[:16]:
            d.text((60, y), ln, font=f, fill=(140, 150, 165)); y += 30
    img.save(path)


def write_srt(cues, path):
    def ts(t):
        h, r = divmod(t, 3600); m, s = divmod(r, 60)
        return f'{int(h):02}:{int(m):02}:{int(s):02},{int((s % 1) * 1000):03}'
    n = 1
    with open(path, 'w', encoding='utf-8') as f:
        for c in cues:
            if c['kind'] != 'dialogue':
                continue
            f.write(f"{n}\n{ts(c['t'])} --> {ts(c['end'])}\n{c['speaker']}: {c['text']}\n\n")
            n += 1


DEFAULT_VIDEO = {'rhythm': 'hold', 'max_hold': 8.0, 'min_hold': 2.5, 'min_line': 1.2, 'push': 0.06, 'insert_zoom': 1.4}
AUTO_CROPS = {'left': (0.0, 0.08, 0.62, 0.84), 'right': (0.38, 0.08, 0.62, 0.84), 'center': (0.2, 0.15, 0.6, 0.7)}


def video_config(project, override=None):
    """project.yaml `video:` block over DEFAULT_VIDEO, then CLI overrides (None values ignored)."""
    cfg = dict(DEFAULT_VIDEO)
    try:
        import yaml
        d = yaml.safe_load(open(os.path.join(project, 'project.yaml'), encoding='utf-8')) or {}
        cfg.update({k: v for k, v in (d.get('video') or {}).items() if v is not None})
    except Exception:
        pass
    for k, v in (override or {}).items():
        if v is not None:
            cfg[k] = v
    return cfg


def load_shot_crops(project):
    """{shot name: {'crops': {name: (x,y,w,h) fractions}, 'faces': {SPEAKER: crop name}}} from shots/shots.yaml."""
    out = {}
    for fn in ('shots.yaml', 'library.yaml'):
        p = os.path.join(project, 'shots', fn)
        if os.path.exists(p):
            try:
                import yaml
                d = yaml.safe_load(open(p, encoding='utf-8')) or {}
            except Exception:
                return out
            for name, e in (d.get('shots') or {}).items():
                e = e or {}
                crops = {k: tuple(float(x) for x in v) for k, v in (e.get('crops') or {}).items()}
                faces = {str(k).upper(): v for k, v in (e.get('faces') or {}).items()}
                if crops:
                    out[name] = {'crops': crops, 'faces': faces}
            break
    return out


def crop_image(src, box, path):
    """Cut `box` (x,y,w,h as fractions of the image) out of src at full resolution, squared up to 16:9 around its
    centre, and save it frame-sized."""
    img = Image.open(src).convert('RGB')
    iw, ih = img.size
    x, y, w, h = box
    cx, cy = (x + w / 2) * iw, (y + h / 2) * ih
    pw, ph = w * iw, h * ih
    if pw / ph > W / H:
        ph = pw * H / W
    else:
        pw = ph * W / H
    pw, ph = min(pw, iw), min(ph, ih)
    l = min(max(cx - pw / 2, 0), iw - pw); t = min(max(cy - ph / 2, 0), ih - ph)
    img.crop((int(l), int(t), int(l + pw), int(t + ph))).resize((W, H), Image.LANCZOS).save(path)
    return path


def crop_for_speaker(shot_info, speaker):
    if not shot_info:
        return None
    sp = (speaker or '').upper()
    name = shot_info['faces'].get(sp)
    if name is None:
        base = sp.split('-')[0].lower().replace(' ', '')
        for k in shot_info['crops']:
            if k.lower().replace(' ', '').replace('-', '') == base:
                name = k
                break
    return name if name in shot_info['crops'] else None


def plan_segments(visual, cues, total, cfg, crops_by_shot, work):
    """Expand (img, t0, shot_name) holds into (image_path, t0) segments according to cfg['rhythm'].
    hold:    one picture per hold (the old behaviour).
    beat:    a hold longer than max_hold alternates wide -> insert -> wide ..., cutting on the nearest line boundary.
    speaker: cut to the speaker's crop on every speaker change (shots.yaml crops:/faces:), wide in the gaps, and
             the beat keeps running inside anything longer than max_hold — crop -> wide -> crop within a long line."""
    rhythm = cfg['rhythm']
    max_hold, min_hold, zoom = float(cfg['max_hold']), float(cfg['min_hold']), float(cfg['insert_zoom'])
    min_line = float(cfg.get('min_line', 1.2))
    dlg = [c for c in cues if c['kind'] == 'dialogue']
    segs = []
    made = {}

    def view(src, shot, name):
        if name == 'wide':
            return src
        key = (src, name)
        if key not in made:
            box = (crops_by_shot.get(shot) or {}).get('crops', {}).get(name) or AUTO_CROPS[name]
            if name in AUTO_CROPS and shot not in crops_by_shot:
                # auto inserts: a zoom-in on a third of the frame
                x, y, w, h = box
                f = 1 / zoom
                box = (x + w * (1 - f) / 2, y + h * (1 - f) / 2, w * f, h * f)
            made[key] = crop_image(src, box, os.path.join(work, f'crop-{len(made):03d}.png'))
        return made[key]

    def boundaries(t0, t1):
        pts = set()
        for c in dlg:
            for t in (c['t'], c['end']):
                if t0 + min_hold <= t <= t1 - min_hold:
                    pts.add(round(t, 3))
        return sorted(pts)

    def beat(src, shot, t0, t1, home='wide'):
        """alternate home / other views across [t0, t1). home='wide': wide -> insert -> wide -> next insert.
        home=<crop>: crop -> wide -> crop -> wide."""
        names = list((crops_by_shot.get(shot) or {}).get('crops', {}).keys()) or ['left', 'right', 'center']
        others = ['wide'] if home != 'wide' else [n for n in names if n != home]
        out, cur, k, at_home = [], t0, 0, True
        pts = boundaries(t0, t1)
        while True:
            name = home if at_home else others[k % len(others)]
            if not at_home:
                k += 1
            out.append((view(src, shot, name), cur))
            if t1 - cur <= max_hold + min_hold:
                break
            target = cur + max_hold
            near = [p for p in pts if abs(p - target) <= max_hold / 2 and p > cur + min_hold]
            cur = min(near, key=lambda p: abs(p - target)) if near else target
            at_home = not at_home
        return out

    for i, (src, t0, shot) in enumerate(visual):
        t1 = visual[i + 1][1] if i + 1 < len(visual) else total
        if shot is None or rhythm == 'hold':
            segs.append((src, t0)); continue
        if rhythm == 'beat':
            segs += beat(src, shot, t0, t1); continue
        # speaker
        info = crops_by_shot.get(shot)
        pieces, cur = [], t0
        for c in dlg:
            if c['end'] <= t0 or c['t'] >= t1:
                continue
            name = crop_for_speaker(info, c['speaker'])
            a, b = max(c['t'], t0), min(c['end'], t1)
            if name and b - a >= min_line:
                if a > cur:
                    pieces.append(('wide', cur, a))
                pieces.append((name, a, b)); cur = b
        if cur < t1:
            pieces.append(('wide', cur, t1))
        # merge neighbours with the same view; swallow gaps shorter than min_hold; beat anything too long
        merged = []
        for nm, a, b in pieces:
            if merged and (merged[-1][0] == nm or (b - a < min_line and nm == 'wide')):
                merged[-1] = (merged[-1][0], merged[-1][1], b)
            else:
                merged.append((nm, a, b))
        for nm, a, b in merged:
            if b - a > max_hold + min_hold:   # the beat keeps running inside a long line or a long gap
                segs += beat(src, shot, a, b, home=nm)
            else:
                segs.append((view(src, shot, nm), a))
    return segs


def render(cues, total, mix_wav, project, out_dir, warnings, fmt_only=False, video=None):
    work = os.path.join(out_dir, 'frames')
    os.makedirs(work, exist_ok=True)
    shots = os.path.join(project, 'shots')
    cfg = video_config(project, video)

    visual = []   # (image_path, start)
    for c in cues:
        if c['kind'] == 'cut':
            p = find_asset(shots, c['arg'], ['.png', '.jpg', '.jpeg', '.webp'])
            if not p:
                p = os.path.join(work, f'missing-{c["arg"]}.png')
                render_placeholder(c['arg'], p, project)
                warnings.append(f"shot {c['arg']!r} not found in shots/ (src line {c['src_line']}); placeholder used")
            visual.append((p, c['t'], c['arg']))
        elif c['kind'] == 'card':
            p = os.path.join(work, f'card-{len(visual):03d}.png')
            render_card(c['arg'], p)
            visual.append((p, c['t'], None))
        elif c['kind'] == 'stamp':
            base = visual[-1][0] if visual else None
            p = os.path.join(work, f'stamp-{len(visual):03d}.png')
            if base is None:
                render_card(c['arg'], p)
            else:
                render_stamp(base, c['arg'], p)
            visual.append((p, c['t'], None))
        elif c['kind'] == 'overlay':
            base = visual[-1][0] if visual else None
            ov = find_asset(os.path.join(shots, 'overlays'), c['arg'], ['.png', '.webp'])
            if not ov:
                warnings.append(f"overlay {c['arg']!r} not found in shots/overlays/ (src line {c['src_line']}); skipped")
                continue
            p = os.path.join(work, f'overlay-{len(visual):03d}.png')
            if base is None:
                render_card('', p); base = p
            render_overlay(base, ov, p)
            visual.append((p, c['t'], None))
    if not visual or visual[0][1] > 0:
        p = os.path.join(work, 'opening.png')
        render_card('', p)
        visual.insert(0, (p, 0.0, None))
    dedup = []
    for img, t, shot in visual:
        if dedup and abs(dedup[-1][1] - t) < 0.01:
            dedup[-1] = (img, t, shot)
        else:
            dedup.append((img, t, shot))
    visual = plan_segments(dedup, cues, total, cfg, load_shot_crops(project), work)
    warnings.append(f"video rhythm: {cfg['rhythm']} (max_hold {cfg['max_hold']}s, push {cfg['push']}); {len(visual)} segments")

    write_srt(cues, os.path.join(out_dir, 'episode.srt'))

    parts = []
    for i, (img, t0) in enumerate(visual):
        t1 = visual[i + 1][1] if i + 1 < len(visual) else total
        dur = max(0.04, t1 - t0)
        frames = max(1, int(round(dur * FPS)))
        clip = os.path.join(work, f'clip-{i:03d}.mp4')
        push = float(cfg['push'])
        z = f"'min(1+{push}*on/{frames},{1 + push})'" if push > 0 else "'1'"
        vf = (f"scale={W*2}:{H*2}:force_original_aspect_ratio=increase,crop={W*2}:{H*2},"
              f"zoompan=z={z}:d={frames}:x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':s={W}x{H}:fps={FPS},"
              f"format=yuv420p")
        ffmpeg(['-loop', '1', '-framerate', str(FPS), '-i', img, '-vf', vf, '-frames:v', str(frames),
                '-c:v', 'libx264', '-preset', 'veryfast', '-crf', '20', clip])
        parts.append(clip)

    lst = os.path.join(work, 'concat.txt')
    with open(lst, 'w') as f:
        for p in parts:
            f.write(f"file '{p}'\n")
    out = os.path.join(out_dir, 'episode.mp4')
    ffmpeg(['-f', 'concat', '-safe', '0', '-i', lst, '-i', mix_wav,
            '-c:v', 'copy', '-c:a', 'aac', '-b:a', '192k', '-shortest', out])
    return out
