"""Render auditable counts from the two reports with no external assets."""

import json
from pathlib import Path

ROOT = Path(__file__).parent


def get_data():
    image = json.loads((ROOT / "image-current.json").read_text())
    controls = json.loads((ROOT / "controls.json").read_text())
    assert image["detector_sha256"] == controls["detector_sha256"]
    out = {}
    for split in ("held-out", "development"):
        base = image["splits"][split]["summary"]
        extra = controls["splits"][split]["summary"]
        assert base["clean"] == extra["clean"]
        rows = []
        for name, counts in [
            ("Original RGB", base["clean"]),
            ("Grayscale", extra["mono_only"]),
            ("Color JPEG", extra["jpeg_only"]),
            ("Reduced size + blur", base["reduced_blur"]),
            ("Dim grayscale JPEG", base["dark_mono"]),
        ]:
            assert counts["fall"]["runs"] == 15 and counts["adl"]["runs"] == 20
            rows.append([name, counts["fall"]["flagged"], counts["adl"]["flagged"]])
        out[split] = rows
    return out


HTML = """<!doctype html>
<html lang="en"><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Fall detection under poor visibility</title>
<style>
*{box-sizing:border-box}
:root{color-scheme:light dark;--ink:var(--foreground,light-dark(#163630,#f4f6f6));--sub:var(--muted-foreground,light-dark(#495d62,#bbcecf));--hair:var(--border,light-dark(#d3dcdb,#344746));--fill:var(--chart-2,light-dark(#00836d,#59ddbf));--empty:var(--secondary,light-dark(#e8edeb,#303d41))}
body,main{margin:0;padding:0;color:var(--ink);font:14px/1.42 var(--font-sans,system-ui,sans-serif)}
main{max-width:850px;margin-inline:auto}
header,nav,.labels,.row,.keys{display:flex;align-items:center;gap:8px}
header{justify-content:space-between;flex-wrap:wrap}
h2{margin:0;font-size:18px;letter-spacing:-.035em}
nav{gap:3px;border:1px solid var(--hair);border-radius:20px;padding:3px}
button{cursor:pointer;color:color-mix(in srgb,var(--sub),var(--ink) 30%);font:inherit;font-size:12px;border:0;background:transparent;padding:5px 11px;border-radius:15px}
button[aria-pressed=true]{color:var(--ink);font-weight:650;background:var(--empty)}
p{margin:9px 0;color:color-mix(in srgb,var(--sub),var(--ink) 30%);font-size:13px}
.labels,.row{display:grid;grid-template-columns:minmax(132px,1.1fr) 2.1fr 64px 92px;gap:12px}
.labels{color:color-mix(in srgb,var(--sub),var(--ink) 30%);font-size:12px;padding:7px 0}
.row{border-top:1px solid var(--hair);padding:13px 0;min-height:46px}
.labels span:nth-child(n+3),b{text-align:right;font-variant-numeric:tabular-nums}
b{font-weight:600}
.bar{display:grid;grid-template-columns:repeat(15,1fr);gap:3px}
i{height:19px;background:color-mix(in srgb,var(--ink) 17%,transparent);border-radius:3px}
.hit{background:var(--fill)}
.keys{font-size:12px;color:color-mix(in srgb,var(--sub),var(--ink) 30%);gap:7px;margin-top:7px}
.keys i{height:10px;width:10px;display:inline-block}
.keys i:nth-of-type(2){margin-left:11px}
@media(max-width:545px){.row,.labels{grid-template-columns:1fr 56px 74px;gap:5px}.bar{grid-column:1/-1;grid-row:2}.labels span:nth-child(2){display:none}.row{padding:8px 0}i{height:11px}.row span{font-size:13px}p{font-size:12px}h2{font-size:16px}}
</style>
<main>
<header><h2>Which falls were flagged?</h2><nav aria-label="Choose replay group"><button data-set="held-out" aria-pressed="true">Test clips</button><button data-set="development" aria-pressed="false">Development</button></nav></header>
<p>Each row replays the same 15 staged falls and 20 everyday activities. A single flag anywhere in a clip counts.</p>
<div class="labels"><span>Image condition</span><span>One block per fall clip</span><span>Flagged</span><span>False flags</span></div>
<div id="rows" aria-live="polite"></div>
<div class="keys"><i class="hit"></i>Fall flagged<i></i>Fall missed</div>
<p>Both groups have been reviewed before. These simulated conditions do not measure accuracy in the monitored rooms or the performance of Ring night vision.</p>
</main>
<script>
const groups=DATA
const show=key=>{
 document.querySelectorAll('button').forEach(b=>b.setAttribute('aria-pressed',String(b.dataset.set===key)))
 document.getElementById('rows').innerHTML=groups[key].map(([label,n,other])=>'<div class="row"><span>'+label+'</span><div class="bar" aria-hidden="true">'+Array.from({length:15},(_,i)=>'<i class="'+(i<n?'hit':'')+'"></i>').join('')+'</div><b>'+n+' / 15</b><b>'+other+' / 20</b></div>').join('')
}
document.querySelectorAll('button').forEach(b=>b.onclick=()=>show(b.dataset.set))
show('held-out')
</script></html>"""

if __name__ == "__main__":
    (ROOT / "visibility.html").write_text(HTML.replace("DATA", json.dumps(get_data())))
