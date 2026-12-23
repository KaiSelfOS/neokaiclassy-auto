from PIL import Image, ImageDraw

BG = (250, 249, 242)
INK = (20, 20, 24)
SKIN = (247, 238, 222)

def draw_host(pose, out_path):
    img = Image.new("RGB", (1280, 720), BG)
    d = ImageDraw.Draw(img)
    cx, cy = (420 if pose == "side_text" else 640), 270

    # Round comic head with black ink outline
    d.ellipse([cx-68, cy-68, cx+68, cy+68], fill=SKIN, outline=INK, width=6)
    # Eyebrows & eyes
    d.line([(cx-36, cy-22), (cx-10, cy-16)], fill=INK, width=5)
    d.line([(cx+10, cy-16), (cx+36, cy-22)], fill=INK, width=5)
    d.ellipse([cx-28, cy-10, cx-16, cy+2], fill=INK)
    d.ellipse([cx+16, cy-10, cx+28, cy+2], fill=INK)
    d.line([(cx-18, cy+26), (cx+18, cy+26)], fill=INK, width=5)

    # Torso & legs
    d.line([(cx, cy+68), (cx, cy+230)], fill=INK, width=7)
    d.line([(cx, cy+230), (cx-38, cy+360)], fill=INK, width=7)
    d.line([(cx, cy+230), (cx+38, cy+360)], fill=INK, width=7)

    if pose in ("point", "side_text"):
        # Left arm down, right arm pointing up with index finger
        d.line([(cx, cy+105), (cx-55, cy+185)], fill=INK, width=7)
        d.line([(cx, cy+105), (cx+58, cy+135), (cx+68, cy+65)], fill=INK, width=7)
        d.ellipse([cx+58, cy+45, cx+78, cy+72], fill=SKIN, outline=INK, width=4)
        d.line([(cx+68, cy+45), (cx+68, cy+22)], fill=INK, width=6)
    elif pose == "shrug":
        d.line([(cx, cy+105), (cx-65, cy+145), (cx-95, cy+105)], fill=INK, width=7)
        d.line([(cx, cy+105), (cx+65, cy+145), (cx+95, cy+105)], fill=INK, width=7)
    else:
        d.line([(cx, cy+105), (cx-52, cy+190)], fill=INK, width=7)
        d.line([(cx, cy+105), (cx+52, cy+190)], fill=INK, width=7)

    img.save(out_path, quality=95)

for p in ["point", "shrug", "idle", "side_text"]:
    draw_host(p, f"assets/host/{p}.png")
print("[OK] Host sprites ready!")
