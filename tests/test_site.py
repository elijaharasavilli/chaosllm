"""The website (docs/) must stay true: real code, real line numbers, real scenario names, no dead local links."""
import html
import re
from pathlib import Path

from chaosllm.fix.finders import scan_path
from chaosllm.scenarios import SCENARIOS

ROOT = Path(__file__).resolve().parent.parent
PAGE = (ROOT / "docs" / "index.html").read_text(encoding="utf-8")


def text(fragment: str) -> str:
    return html.unescape(re.sub(r"<[^>]+>", "", fragment))


def test_code_on_the_page_is_the_real_tutorial_agent():
    shown = re.findall(r"<li(?: class=\"bad\")?>(.*?)</li>", re.search(r'<ol id="code".*?>(.*?)</ol>', PAGE, re.S)[1], re.S)
    real = (ROOT / "examples" / "tutorial_agent.py").read_text(encoding="utf-8").splitlines()[24:40]
    assert [text(s) for s in shown] == real


def test_robust_code_is_real_too():
    shown = re.search(r'id="robust-code">(.*?)</script>', PAGE, re.S)[1]
    assert shown in (ROOT / "examples" / "robust_agent.py").read_text(encoding="utf-8")


def test_marked_lines_are_what_scan_finds():
    found = {f.line for f in scan_path(ROOT / "examples" / "tutorial_agent.py")}
    assert found == {int(n) for n in re.findall(r"<p>Line (\d+)\.", PAGE)}


def test_every_scenario_has_its_own_crash():
    shown = [text(s) for s in re.findall(r'class="shot".*?<span>(.*?)</span>', PAGE, re.S)]
    real = [re.sub(r" \((429|503|400|404|mixed)\)$", "", s.title)
            for s in SCENARIOS.values()]
    assert shown == real and len(shown) == 36
    assert f"{len(real)} ways" in PAGE and f"{len(real)} crash tests" in PAGE


def test_files_the_page_uses_exist():
    css = (ROOT / "docs" / "site" / "style.css").read_text(encoding="utf-8")
    used = [ROOT / "docs" / u for u in re.findall(r'(?:src|href)="(site/[^"]+)"', PAGE)]
    used += [ROOT / "docs" / "site" / u for u in re.findall(r"url\(([^)]+)\)", css)]
    assert len(used) > 8 and [str(u) for u in used if not u.exists()] == []
    ids = set(re.findall(r'\bid="([^"]+)"', PAGE))
    assert all(a in ids for a in re.findall(r'href="#([^"]+)"', PAGE))
