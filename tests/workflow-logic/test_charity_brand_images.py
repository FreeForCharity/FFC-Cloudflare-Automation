"""Tests for scripts/generate-charity-brand-images.py and its use by the refill.

Clarke, 2026-12-13: a charity site gets "a very clean replacement" for Free For
Charity's logo, photos and icons that relates to the charity, and its tab icon
must match the site's own header mark ("Branded graphics, own photos first").
The generator must replace only FFC's originals or the neutral placeholders,
never an image the charity supplied, and keep white text readable on the
colour it picks.

Run: python3 tests/workflow-logic/test_charity_brand_images.py
"""

from __future__ import annotations

import hashlib
import importlib.util
import pathlib
import shutil
import subprocess
import sys
import tempfile

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from wf_report import harden_report_streams

ROOT = pathlib.Path(__file__).resolve().parents[2]
GEN = ROOT / "scripts" / "generate-charity-brand-images.py"
PLACEHOLDERS = ROOT / "assets" / "site-placeholders"
UPDATE = ROOT / "scripts" / "Update-CharitySiteFromApplication.ps1"
WF_708 = ROOT / ".github" / "workflows" / "708-website-refill-from-application.yml"
HAVE_PIL = importlib.util.find_spec("PIL") is not None


def load_gen():
    spec = importlib.util.spec_from_file_location("gen", GEN)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def sha(p: pathlib.Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def public_with_placeholders(td: pathlib.Path) -> pathlib.Path:
    pub = td / "public"
    (pub / "Images").mkdir(parents=True)
    for rel in ("Images/logo.webp", "Images/figma-hero-img.webp", "icon.png", "apple-icon.png"):
        shutil.copyfile(PLACEHOLDERS / rel, pub / rel)
    return pub


def test_colour_keeps_white_text_readable():
    g = load_gen()
    for name, given in (("Sunny Days", "#FFEE88"), ("Riverbend Food Pantry", ""), ("Afghanistan Affairs", "#0E2742")):
        rgb = g.brand_colour(name, given)
        assert g.contrast_with_white(rgb) >= 4.5, (name, given, rgb)
    assert g.brand_colour("Afghanistan Affairs", "#0E2742") == (0x0E, 0x27, 0x42), "a dark enough colour is kept as given"
    assert g.brand_colour("Same Name", "") == g.brand_colour("Same Name", ""), "the derived colour is stable"


def test_motif_follows_the_mission():
    g = load_gen()
    assert g.pick_motif("Pantry for Adair County") == "food"
    assert g.pick_motif("Jewish War Veterans Post 619") == "veterans"
    assert g.pick_motif("Senior Assistance Mission") == "heart"
    assert g.pick_motif("Cochise Robotics") == "education"
    assert g.pick_motif("Something Else Entirely") == "heart"
    # the name decides before the mission text; short words match whole only
    assert g.pick_motif("We host a monthly fish fry and meal", "Legion in the Woods") == "veterans"
    assert g.pick_motif("A society dedicated to local history", "Mitchell County Historical Society") == "environment"
    assert g.pick_motif("Dedicated volunteers") != "animals"
    # a school booster club is not a brain clinic (stocktonbrainboosters, 2026-12-14)
    assert g.pick_motif("support social enrichment programs at Stockton Schools", "Stockton Brain Boosters") == "education"
    assert g.pick_motif("Support for families after a brain injury") == "health"
    assert g.initials_for("The Afghanistan Affairs") == "AA"
    assert g.initials_for("Steps for Smiles USA") == "SSU"


def test_replaces_placeholders_but_never_the_charitys_own_image():
    if not HAVE_PIL:
        print("    (Pillow not installed; drawing skipped)")
        return
    with tempfile.TemporaryDirectory() as td:
        pub = public_with_placeholders(pathlib.Path(td))
        own = pub / "Images" / "figma-hero-img.webp"
        own.write_bytes(b"the charity's own photo")
        before_own = sha(own)
        before_logo = sha(pub / "Images" / "logo.webp")
        r = subprocess.run(
            [sys.executable, "-X", "utf8", str(GEN), "--public", str(pub), "--name", "Riverbend Food Pantry", "--mission", "We feed families"],
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        assert r.returncode == 0, r.stderr
        assert sha(own) == before_own, "an image the charity supplied was overwritten"
        assert sha(pub / "Images" / "logo.webp") != before_logo, "the placeholder logo was not replaced"
        assert "3 file(s) written" in r.stdout, r.stdout
        assert "food" in r.stdout, r.stdout


def test_icons_come_from_the_header_mark():
    if not HAVE_PIL:
        print("    (Pillow not installed; drawing skipped)")
        return
    from PIL import Image

    with tempfile.TemporaryDirectory() as td:
        pub = public_with_placeholders(pathlib.Path(td))
        mark = pathlib.Path(td) / "mark.png"
        Image.new("RGBA", (40, 40), (200, 154, 59, 255)).save(mark)
        r = subprocess.run(
            [sys.executable, "-X", "utf8", str(GEN), "--public", str(pub), "--name", "Gold Square", "--mark", str(mark)],
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        assert r.returncode == 0, r.stderr
        px = Image.open(pub / "apple-icon.png").convert("RGB").getpixel((90, 90))
        assert px == (200, 154, 59), f"apple icon is not the mark: {px}"


def test_a_wide_wordmark_becomes_the_logo_but_not_the_icons():
    """Live review 2026-12-14 (hclwellness 277x44, shawspousesclub 1280x320): a
    wordmark or banner squashed into a tab icon is unreadable. It becomes the
    logo; the icons are a monogram in the mark's own colour."""
    if not HAVE_PIL:
        print("    (Pillow not installed; drawing skipped)")
        return
    from PIL import Image, ImageDraw

    with tempfile.TemporaryDirectory() as td:
        pub = public_with_placeholders(pathlib.Path(td))
        mark = pathlib.Path(td) / "mark.png"
        im = Image.new("RGBA", (300, 60), (0, 0, 0, 0))
        ImageDraw.Draw(im).rectangle([0, 10, 299, 50], fill=(20, 110, 50, 255))
        im.save(mark)
        r = subprocess.run(
            [sys.executable, "-X", "utf8", str(GEN), "--public", str(pub), "--name", "Wide Mark Health", "--mark", str(mark)],
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        assert r.returncode == 0, r.stderr
        assert "logo: header mark" in r.stdout and "icons: header mark" not in r.stdout, r.stdout
        # the mark's green (darkened to AA), not a colour hashed from the name
        assert "(#107030," in r.stdout, r.stdout
        logo = Image.open(pub / "Images" / "logo.webp").convert("RGBA")
        assert logo.getpixel((logo.size[0] // 2, logo.size[1] // 2))[1] > 90, "the logo is not the wordmark"
        icon = Image.open(pub / "apple-icon.png").convert("RGB")
        # a monogram disc fills the top of the icon; the flat wordmark would leave it white
        assert icon.getpixel((90, 30)) != (255, 255, 255), "the icon is the squashed wordmark"


def test_the_hero_is_round_to_fit_its_round_frame():
    if not HAVE_PIL:
        print("    (Pillow not installed; drawing skipped)")
        return
    from PIL import Image

    with tempfile.TemporaryDirectory() as td:
        pub = public_with_placeholders(pathlib.Path(td))
        r = subprocess.run(
            [sys.executable, "-X", "utf8", str(GEN), "--public", str(pub), "--name", "Round Hero Fund"],
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        assert r.returncode == 0, r.stderr
        hero = Image.open(pub / "Images" / "figma-hero-img.webp").convert("RGBA")
        assert hero.getpixel((3, 3))[3] == 0, "the hero's corner is not transparent"
        assert hero.getpixel((hero.size[0] // 2, hero.size[1] // 2))[3] == 255


def test_the_neutral_hero_is_round_too():
    """Live on caresus.org, 2027-01-01: the neutral hero was a solid square tile
    inside the site's round white frame. Both kinds of placeholder must fit it."""
    if not HAVE_PIL:
        print("    (Pillow not installed; drawing skipped)")
        return
    from PIL import Image

    hero = Image.open(PLACEHOLDERS / "Images" / "figma-hero-img.webp").convert("RGBA")
    w, h = hero.size
    assert w == h, f"the hero frame is a circle, so its picture must be square-sized: {w}x{h}"
    for xy in ((2, 2), (w - 3, 2), (2, h - 3), (w - 3, h - 3)):
        assert hero.getpixel(xy)[3] == 0, f"the neutral hero has a solid corner at {xy}"
    for xy in ((w // 2, 6), (w // 2, h - 7), (6, h // 2), (w - 7, h // 2)):
        assert hero.getpixel(xy)[3] > 200, f"the neutral hero does not fill its circle at {xy}"


def test_every_picture_keeps_the_shape_of_its_slot():
    """A placeholder of another shape is cropped, letterboxed or stretched."""
    if not HAVE_PIL:
        print("    (Pillow not installed; drawing skipped)")
        return
    from PIL import Image

    g = load_gen()
    sizes = {
        "Images/logo.webp": (686, 234),
        "Images/figma-hero-img.webp": (890, 890),
        "Images/Volunteer-with-Us.webp": (1083, 607),
        "Images/support-free-for-charity.webp": (578, 386),
        "Images/og-image.png": (1200, 630),
    }
    for rel, size in sizes.items():
        assert Image.open(PLACEHOLDERS / rel).size == size, f"neutral {rel}"
        drawn = g.TARGETS[rel]((42, 102, 130), "Riverbend Food Pantry", "RFP", "food")
        assert drawn.size == size, f"branded {rel}: {drawn.size}"


def test_short_name_is_used_for_the_wordmark_only():
    if not HAVE_PIL:
        print("    (Pillow not installed; drawing skipped)")
        return
    with tempfile.TemporaryDirectory() as td:
        hashes = []
        for extra in ([], ["--short-name", "RCFP"]):
            pub = public_with_placeholders(pathlib.Path(td) / str(len(extra)))
            r = subprocess.run(
                [sys.executable, "-X", "utf8", str(GEN), "--public", str(pub), "--name", "Riverbend Community Food Pantry", *extra],
                capture_output=True,
                text=True,
                encoding="utf-8",
            )
            assert r.returncode == 0, r.stderr
            hashes.append((sha(pub / "Images" / "logo.webp"), sha(pub / "Images" / "figma-hero-img.webp")))
        assert hashes[0][0] != hashes[1][0], "the short name did not change the wordmark"
        assert hashes[0][1] == hashes[1][1], "the short name changed a picture with no text on it"


def test_refill_and_708_use_it():
    text = UPDATE.read_text(encoding="utf-8")
    assert "generate-charity-brand-images.py" in text and "[string]$MarkPath" in text
    assert "$script:FfcPattern" in text.split("generate-charity-brand-images.py")[0].split("# ---------------------------------------------------------------- images")[1], (
        "branded images must not be drawn while the config still holds FFC's name"
    )
    wf = WF_708.read_text(encoding="utf-8")
    assert "capture-header-mark.mjs" in wf and "--manifest assets/site-placeholders/manifest.json" in wf
    assert "python -m pip install --quiet pillow" in wf


TESTS = [v for k, v in sorted(globals().items()) if k.startswith("test_")]

if __name__ == "__main__":
    harden_report_streams()
    failures = 0
    for t in TESTS:
        try:
            t()
            print(f"  PASS {t.__name__}")
        except AssertionError as e:
            failures += 1
            print(f"  FAIL {t.__name__}: {str(e)[:900]}")
    sys.exit(1 if failures else 0)
