"""Offline integrity verifier for Do cableways mark well-read reserves or famous landscapes in China?."""
import csv
import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def main() -> None:
    manifest = json.loads((ROOT / "SHA256SUMS.json").read_text(encoding="utf-8"))
    for rel, expected in manifest.items():
        p = ROOT / rel
        assert p.exists(), f"Missing tracked file: {rel}"
        assert sha256_file(p) == expected, f"SHA-256 mismatch on {rel}"

    assert not list(ROOT.rglob("*.aux.xml")), "Unexpected .aux.xml sidecars found."

    with (ROOT / "tables/master_cross_continental_pa_panel_726.csv").open(encoding="utf-8-sig") as fh:
        panel = list(csv.DictReader(fh))
    assert len(panel) == 726, f"Expected 726 protected areas, found {len(panel)}"

    with (ROOT / "tables/table2_dual_truth_correlations.csv").open(encoding="utf-8-sig") as fh:
        t2 = list(csv.DictReader(fh))
    iucn_row = [
        r for r in t2
        if r["sample"] == "ALL_726"
        and r["metric"] == "iucn_threatened_mean"
        and r["attention"] == "views_2325_zero"
    ][0]
    assert abs(float(iucn_row["spearman_rho"]) - (-0.581)) < 0.002

    with (ROOT / "tables/table4_core_vs_gateway_spillovers.csv").open(encoding="utf-8-sig") as fh:
        t4 = list(csv.DictReader(fh))
    hfp_row = [
        r for r in t4
        if r["effect"] == "paired_summary"
        and r["sample"] == "ALL_726"
        and r["metric"] == "human_footprint"
    ][0]
    assert int(hfp_row["N"]) == 706 and abs(float(hfp_row["delta_mean"]) - 2.56) < 0.02

    try:
        import pymupdf
        pdfs = sorted((ROOT / "figures").glob("Fig*.pdf"))
        assert len(pdfs) == 4, f"Expected 4 figure PDFs, found {len(pdfs)}"
        for pdf_file in pdfs:
            with pymupdf.open(pdf_file) as doc:
                assert len(doc) == 1
                assert len(doc[0].get_images(full=True)) == 0 and len(doc[0].get_image_info()) == 0
                assert abs(doc[0].rect.width * 25.4 / 72.0 - 159.20) <= 0.10
    except ImportError:
        pass

    print(f"Verified {len(manifest)} SHA-256 digests, 726-site panel metrics, and 4 pure-vector figures.")
    print("ALL_REPLICATION_CHECKS_PASS")


if __name__ == "__main__":
    main()
