"""Windows portable targeted browser acceptance (synthetic input only)."""
import argparse
from pathlib import Path
import numpy as np
from gui_smoke import run

def test_291(page,temp,screens):
    page.wait_for_selector("#blocker",state="hidden")
    assert page.locator("#synthetic").is_visible()
    page.click(".color-btn[data-slot='0']")
    page.check("#normalize")
    page.click("#color-apply")
    page.wait_for_selector("#dialog",state="hidden")
    def matrix(norm):
        page.click("#export")
        page.select_option("#ex-layer","0")
        if norm:page.check("#ex-numeric-normalize")
        with page.expect_download() as info:
            page.click("#dl-csv")
        p=temp/info.value.suggested_filename
        info.value.save_as(p)
        page.wait_for_selector("#dialog",state="hidden")
        return np.loadtxt(p,delimiter=",")
    values=matrix(False)
    assert np.nanmax(values)>1, "normalized display unexpectedly changed raw CSV"
    values01=matrix(True)
    assert np.nanmin(values01)==0 and np.nanmax(values01)==1
    page.click("#file-menu")
    page.click("#file-exit")
    page.click("#exit")
if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("--browser");p.add_argument("--executable",type=Path,required=True)
    p.add_argument("--screenshots",type=Path)
    run(p.parse_args(),scenario=test_291,label="2.9.1 raw-vs-normalized numeric export")
