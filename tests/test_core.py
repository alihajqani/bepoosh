import base64
import io

import pytest
from PIL import Image

from bepoosh.ai.photos import BadImage, prepare
from bepoosh.ai.replies import Cost, ProviderError, Verdict, parse_cost, parse_image, parse_verdict
from bepoosh.config import load, parse_topups
from helpers import jpeg


def test_topups_parse_and_reject_garbage():
    assert parse_topups("50000, 100000") == (50_000, 100_000)
    for bad in ("x", "0", "-5", "", "5,,6"):
        with pytest.raises(ValueError):
            parse_topups(bad)


def test_cost_is_read_from_avalai_estimated_cost():
    real = {"estimated_cost": {"unit": "0.0346812500", "irt": 10083.57, "exchange_rate": 290750}}
    assert parse_cost(real) == Cost(0.03468125, 10_084)
    assert parse_cost({}) == Cost() and parse_cost({"estimated_cost": {"unit": "x"}}) == Cost()
    assert Cost(0.5, 100) + Cost(0.25, 50) == Cost(0.75, 150)


def test_env_file_and_defaults(tmp_path, monkeypatch):
    monkeypatch.delenv("FREE_TRIALS", raising=False)
    f = tmp_path / ".env"
    f.write_text("# c\nBALE_TOKEN='abc'\nADMIN_ID=7\nFREE_TRIALS=\n")
    cfg = load(str(f))
    assert (cfg.bale_token, cfg.admin_id, cfg.free_trials) == ("abc", 7, 1)


def test_prepare_strips_metadata_resizes_and_rejects():
    big = io.BytesIO()
    img = Image.new("RGB", (3000, 2000), "red")
    exif = Image.Exif()
    exif[0x010F] = "SecretCamera"
    img.save(big, "JPEG", exif=exif)
    out = prepare(big.getvalue())
    result = Image.open(io.BytesIO(out))
    assert max(result.size) == 1280 and not result.getexif()
    for bad in (b"not an image", jpeg((100, 100))):
        with pytest.raises(BadImage):
            prepare(bad)


def test_prepare_flattens_transparency():
    png = io.BytesIO()
    Image.new("RGBA", (400, 400), (0, 0, 0, 0)).save(png, "PNG")
    pixel = Image.open(io.BytesIO(prepare(png.getvalue()))).getpixel((10, 10))
    assert min(pixel) > 240  # transparent became white, not black


def test_verdict_fails_closed():
    assert parse_verdict('```json\n{"person":"ok","garment":"ok"}\n```') == Verdict()
    assert parse_verdict('{"person":"minor","garment":"ok"}').ok is False
    for bad in ("sorry I cannot", '{"person":"ok"}', '{"person":"maybe","garment":"ok"}', ""):
        with pytest.raises(ProviderError):
            parse_verdict(bad)


def test_parse_image():
    raw = b"\xff\xd8jpegbytes"
    url = "data:image/png;base64," + base64.b64encode(raw).decode()
    reply = {"choices": [{"message": {"images": [{"image_url": {"url": url}}]}}]}
    assert parse_image(reply) == raw
    for bad in ({}, {"choices": [{"message": {"content": "I cannot do that"}}]},
                {"choices": [{"message": {"images": [{"image_url": {"url": "http://x/y.png"}}]}}]}):
        with pytest.raises(ProviderError):
            parse_image(bad)
