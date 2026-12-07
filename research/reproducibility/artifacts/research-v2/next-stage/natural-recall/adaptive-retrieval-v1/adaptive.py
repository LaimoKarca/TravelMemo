"""Scope reservation, short source identifiers, and small deterministic checks."""
from pathlib import Path
import sys,re,datetime,collections,copy,hashlib,json
H=Path(__file__).resolve().parent; B=H.parent; PREV=B/"simplified-hybrid-v1"
sys.path.insert(0,str(PREV))
from simple import *
from simple import checked as old_checked, PROMPT as OLD_PROMPT
from contract_v2 import fingerprint
from replay_links import link_parts
DIGITS="零〇一二三四五六七八九兩十百千"
DNUM=r"[0-9"+DIGITS+r"]+"
DATE=re.compile(r"(?:(?P<y>"+DNUM+r")年)?(?P<m>"+DNUM+r")月(?P<d>"+DNUM+r")[日號]")
MONEY=re.compile(r"(?:花費|花了|付了|支付)(?:了)?(?:新[台臺]幣)?\s*("+DNUM+r")\s*元")
def number(s):
    if s.isdigit():return int(s)
    digits={c:i for i,c in enumerate("零一二三四五六七八九")};digits.update({"〇":0,"兩":2})
    if all(c in digits for c in s):return int("".join(str(digits[c]) for c in s))
    return ev_num(s,digits)
def ev_num(s,d):
    total=0;n=0
    for c in s:
        if c in d:n=d[c]
        elif c in "十百千":total+=(n or 1)*{"十":10,"百":100,"千":1000}[c];n=0
        else:return None
    return total+n
def literal_dates(q):
    out=[]
    for m in DATE.finditer(q):
        y=number(m["y"]) if m["y"] else None;mo=number(m["m"]);day=number(m["d"])
        try:
            datetime.date(y or 2000,mo,day)
            if y is not None and not 1900<=y<=2100:continue
            out.append({"span":m[0],"value":f"{y:04d}-{mo:02d}-{day:02d}" if y else f"{mo:02d}-{day:02d}"})
        except (ValueError,TypeError):continue
    return out
def date_matches(s,v):return s==v or len(v)==5 and s[5:]==v
def pools(q,ranked,events,trips,k=10):
    lookup={e["id"]:e for e in events};assert set(lookup)==set(ranked) and len(ranked)==len(lookup)
    ds=literal_dates(q)
    ts=[t["id"] for t in trips if len(t["name"])>=3 and t["name"] in q]
    reserved={e["id"] for e in events if any(date_matches(e["date"],d["value"]) for d in ds) or e["trip_id"] in ts}
    selected=[i for i in ranked if i in reserved]
    a=list(dict.fromkeys(selected+ranked))[:k]
    return ranked[:k],a,{"dates":ds,"trips":ts,"reserved":selected,"truncated":len(selected)>k}
class ShortSources(Sources):
    def __init__(self,events,trips):
        self.trip_records=trips
        self.trip_fps={e["trip_id"]:fingerprint(trips[e["trip_id"]]) for e in events}
        super().__init__([{**e,"trip_name":trips[e["trip_id"]]["name"]} for e in events])
        new={};i=0
        for row in self.public:
            eid=row["event_id"];e=self.events[eid]
            tid=e["trip_id"];name=e["trip_name"];old=eid+".trip_name"
            self.refs[old]={"id":old,"event":eid,"field":"trip_name","quote":name,"start":0,"end":len(name),"version":e["version"],"sha":fingerprint(e)}
            row["sources"].append({"id":old,"field":"trip_name","text":name})
            for s in row["sources"]:
                i+=1;sid=f"S{i:03d}";new[sid]={**self.refs[s["id"]],"id":sid};s["id"]=sid
        self.refs=new
    def resolve(self,ids):
        if any(fingerprint(self.trip_records[t])!=h for t,h in self.trip_fps.items()):return None
        return super().resolve(ids)
def public_packet(q,src,universe,scope):
    coverage=[]
    for d in scope["dates"]:
        es=[e["id"] for e in universe if date_matches(e["date"],d["value"])]
        coverage.append({"literal":d["span"],"date":d["value"],"records":len(es),"provided":sum(i in src.events for i in es)})
    return {"question":q,"date_coverage":coverage,"events":[{"event_id":r["event_id"],"trip_id":r["trip_id"],"position":r["position"],"sources":[[s["id"],s["field"],s["text"]] for s in r["sources"]]} for r in src.public]}
PROMPT=OLD_PROMPT.replace("兩事件都須在本part來源中","兩事件均須在同一回答的來源中")+"""\n來源是短ID如S001，只能選第一欄ID，不拼接事件ID；event_id/reference_id使用事件的event_id。trip_name 是真實旅程名稱，可引用。date_coverage 由系統計算，records==provided 才表示該明示日期全部已記載事件均提供（不代表真實世界全部）。明示日期與明示花費必須逐項提交checks，query_span應包含完整日期/花費原句；不需要把使用者記憶信心當條件。日期年份未明示可使用MM-DD，不得假定年份。隔天關係應以next_day提交。未記載所問屬性就說缺少，不以地點、同類活動或其他事件填補。對缺少範圍或歧義說明具體原因。回答以原文支持的動作為準，不把點餐寫成已喝完或已吃完。"""
def check_response(obj,q,src,engine,owner):
    if obj.status!="supported_proposal":return old_checked(obj,q,src,engine,owner)
    linked,links=link_parts(obj,src)
    r=old_checked(linked,q,src,engine,owner);r["links"]=links
    if r["status"]!="supported_proposal":return r
    checks=[c for p in linked.parts for c in p.checks]
    issues=[]
    # Independently parse syntactically explicit literals, not language/intent.
    for d in literal_dates(q):
        matches=[c for c in checks if c.kind=="date" and d["span"] in c.query_span and date_matches(engine.events[c.event_id]["date"],d["value"])]
        if not matches:issues.append({"span":d["span"],"reason":"missing or mismatched literal date check"})
    for m in MONEY.finditer(q):
        n=number(m[1])
        if n is None:continue
        def amount(c):
            try:return float(c.value)==n
            except ValueError:return False
        if not any(c.kind=="price" and m[0] in c.query_span and amount(c) for c in checks):issues.append({"span":m[0],"reason":"missing or mismatched literal expense check"})
    if issues:return {**r,"status":"needs_clarification","ids":[],"located":r["ids"],"literal_issues":issues}
    return r
