"""The banner that a shop posts with its link. Needs Google Chrome and the fonts Lalezar and Vazirmatn.

python3 brand/banner.py                    the general banner
python3 brand/banner.py "مزون لیان"        with the shop's name on the label
python3 brand/banner.py "مزون لیان" --logo brand/shops/lian-logo.png    and its logo beside the name
python3 brand/banner.py --blank            with an empty label, to write on by hand
"""
import argparse
import base64
import html
import subprocess
import tempfile
from pathlib import Path

HERE = Path(__file__).parent
NAVY, SKY, ICE, SAFFRON, POMEGRANATE = "#10294A", "#3BA9EE", "#F4FBFF", "#FFC53D", "#E4475B"
WIDTH, HEIGHT = 1080, 1350

# The same person as in the logo, in three clothes. Drawn in the logo's own coordinates.
HEAD = f'<circle cx="512" cy="304" r="108" fill="{NAVY}"/>'
NECK = "M428 452 Q512 540 596 452 L688 484 Q716 494 730 520"
SHORT = f"{NECK} L796 648 L700 700 L668 646 V1300 H356 V646 L324 700 L228 648 L294 520 Q308 494 336 484 Z"
LONG = f"{NECK} L806 880 L712 902 L668 690 V1300 H356 V690 L312 902 L218 880 L294 520 Q308 494 336 484 Z"
COAT = f"{NECK} L806 880 L712 902 L672 690 L712 1300 H312 L352 690 L312 902 L218 880 L294 520 Q308 494 336 484 Z"


def cloth(path: str, fill: str) -> str:
    return f'<path d="{path}" fill="{fill}" stroke="{fill}" stroke-width="28" stroke-linejoin="round"/>'


TEE = cloth(SHORT, SKY) + HEAD
PLAID = f"""<defs><pattern id="plaid" width="104" height="104" patternUnits="userSpaceOnUse" x="460">
<rect width="104" height="104" fill="{POMEGRANATE}"/><rect width="52" height="104" fill="{NAVY}" opacity=".38"/>
<rect width="104" height="52" fill="{NAVY}" opacity=".38"/></pattern></defs>
{cloth(LONG, "url(#plaid)")}<path d="M512 520 V1300" stroke="{NAVY}" stroke-width="10"/>
{"".join(f'<circle cx="512" cy="{y}" r="11" fill="{ICE}"/>' for y in range(590, 1300, 104))}
<path d="M424 440 L512 528 L446 588 L388 470 Z M600 440 L512 528 L578 588 L636 470 Z" fill="{POMEGRANATE}"
 stroke="{NAVY}" stroke-width="10" stroke-linejoin="round"/>{HEAD}"""
OPEN_COAT = f"""{cloth(COAT, SAFFRON)}<path d="M436 462 Q512 540 588 462 L560 1320 H464 Z" fill="{NAVY}"/>
<path d="M428 446 L478 760 L366 640 L396 590 L350 560 Z M596 446 L546 760 L658 640 L628 590 L674 560 Z" fill="{SAFFRON}"
 stroke="{NAVY}" stroke-width="10" stroke-linejoin="round"/>{HEAD}"""


def mirror(name: str, x: int, y: int, width: int, person: str) -> str:
    """An arch that runs off the bottom of the banner."""
    r = width / 2
    arch = f"M{x} {HEIGHT + 60} V{y + r} A{r} {r} 0 0 1 {x + width} {y + r} V{HEIGHT + 60} Z"
    scale = width / 640
    return f"""<clipPath id="{name}"><path d="{arch}"/></clipPath><path d="{arch}" fill="{ICE}"/>
<g clip-path="url(#{name})"><g transform="translate({x + r - 512 * scale} {y + 20 * scale}) scale({scale})">{person}</g>
<path d="M{x + width * .13} {y + r} A{r * .74} {r * .74} 0 0 1 {x + width * .26} {y + r * .46}" fill="none" stroke="{SKY}"
 stroke-width="{width * .042}" stroke-linecap="round"/></g>
<path d="{arch}" fill="none" stroke="{NAVY}" stroke-width="{width * .062}"/>"""


def label(text: str, logo: Path | None) -> str:
    """A woven clothes label, sewn on at both ends. The logo fills its right end from edge to edge."""
    size = 96 if len(text) <= 14 else 70 if len(text) <= 22 else 50
    picture = ""
    if logo:
        kind = "svg+xml" if logo.suffix == ".svg" else logo.suffix[1:].replace("jpg", "jpeg")
        picture = f'<img src="data:image/{kind};base64,{base64.b64encode(logo.read_bytes()).decode()}">'
    return f"""<div class="label{' with-logo' if logo else ''}">{picture or "<i></i>"}<b style="font-size:{size}px">{html.escape(text)}</b><i></i></div>"""


def page(shop: str | None, logo: Path | None = None) -> str:
    mark = (HERE / "bepoosh-mark.svg").read_text().replace('id="g"', 'id="logo"').replace("url(#g)", "url(#logo)")
    mark = mark.replace('viewBox="0 0 1024 1024" width="1024" height="1024"', 'viewBox="236 150 552 716"')
    return f"""<!doctype html><meta charset="utf-8"><style>
*{{margin:0;box-sizing:border-box}} body{{width:{WIDTH}px;height:{HEIGHT}px;background:{SKY};color:{NAVY};direction:rtl;
 position:relative;overflow:hidden;font-family:Vazirmatn}}
.brand{{position:absolute;top:64px;right:72px;display:flex;align-items:center;gap:20px;font:900 58px Vazirmatn}}
.brand svg{{height:88px}}
h1{{position:absolute;top:172px;right:72px;left:72px;font:400 172px/1.02 Lalezar}}
p{{position:absolute;top:530px;right:76px;font:600 46px/1.5 Vazirmatn}}
.scene{{position:absolute;inset:0}}
.label{{position:absolute;bottom:48px;left:50%;transform:translateX(-50%);min-width:660px;max-width:960px;height:156px;
 background:{ICE};display:flex;align-items:center;justify-content:space-between;gap:30px;padding:0 26px;
 box-shadow:0 0 0 9px {NAVY}}}
.label b{{font-family:Lalezar;font-weight:400;white-space:nowrap;line-height:1;padding-top:8px;flex:1;text-align:center}}
.label i{{height:112px;border-right:7px dashed {SKY}}}
.with-logo{{height:206px;padding-right:0;bottom:44px}} .with-logo img{{height:206px}} .with-logo i{{height:160px}}
</style><svg class="scene" viewBox="0 0 {WIDTH} {HEIGHT}">{mirror("a", 24, 800, 300, TEE)}
{mirror("c", 756, 800, 300, OPEN_COAT)}{mirror("b", 330, 640, 420, PLAID)}</svg>
<div class="brand">{mark}<span>بپوش</span></div><h1>قبل از خرید،<br>تنتان ببینید</h1><p>پرو مجازی لباس، با عکس خودتان</p>
{"" if shop is None else label(shop, logo)}"""


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("name", nargs="*", help="the shop's name")
    parser.add_argument("--logo", type=Path)
    parser.add_argument("--blank", action="store_true")
    args = parser.parse_args()
    word = " ".join(args.name).strip()
    shop, name = (word, word.replace("/", "-")) if word else ("", "blank") if args.blank else (None, "general")
    out = HERE / f"banner-{name.replace(' ', '-')}.png"
    with tempfile.TemporaryDirectory() as folder:
        source = Path(folder) / "banner.html"
        source.write_text(page(shop, args.logo), encoding="utf-8")
        subprocess.run(["google-chrome", "--headless", "--disable-gpu", "--hide-scrollbars", f"--user-data-dir={folder}/c",
                        f"--window-size={WIDTH},{HEIGHT}", "--force-device-scale-factor=2", f"--screenshot={out}",
                        source.as_uri()], check=True, capture_output=True, timeout=60)
    print(out)


if __name__ == "__main__":
    main()
