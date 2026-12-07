"""R2: shared conservative attribution guard. No threshold tuning."""
import re
import nli_pilot as v1
import nli_r1 as r1
import evidence_executor as ev
from paired import H,load,write
ORIGINAL_LOCAL=ev.local
ORIGINAL_SAFE=ev.safe
ATTRIBUTION=re.compile(r"(?:替|幫|代|為|給|送給|帶給|買給)(?:了)?(?:我的?|他們的?|她們的?)?(?:同事|同學|家人|親友|友人|朋友|孩子|小孩|爸媽|父母|客人|別人|他人|伴侶|男友|女友)")
def safe(s):
    return ORIGINAL_SAFE(s) and not ATTRIBUTION.search(s)
def local(a,e):
    # Typed metadata remains independent of the person mentioned in a narrative.
    if a["atom"] in e["hard"] or a.get("op")=="not_required":return ORIGINAL_LOCAL(a,e)
    if ATTRIBUTION.search(e["notes"]) and a.get("field") in {"drink","dish","price","activity","experience",None}:
        return ev.proof(ev.UNK,reason="beneficiary/actor attribution unresolved")
    return ORIGINAL_LOCAL(a,e)
def negatives():
    a=lambda f,v:{"atom":"a","kind":"condition","field":f,"op":"semantic","value":v}
    return r1.negative()+[(a("drink","咖啡"),"我幫同學買咖啡。"),(a("dish","水餃"),"我代同事買了水餃。"),(a("drink","紅茶"),"我買給家人一杯紅茶。"),(a("price",70),"我替客人付了七十元。")]
def install():
    ev.safe=safe;ev.local=local
    v1.pairs=r1.action_pairs;v1.NLI.evidence=r1.evidence;v1.negcases=negatives
def main():
    install()
    orig=v1.write
    v1.write=lambda n,v:orig("nli-r2-pilot.json" if n=="nli-pilot.json" else n,v)
    v1.main()
if __name__=="__main__":main()
