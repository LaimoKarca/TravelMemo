"""Minimal typed executor v2; source snapshots are read-only. No model calls."""
from __future__ import annotations
import re, unicodedata, itertools, copy
from collections import defaultdict
from datetime import date, timedelta
from backend.temporal_recall import _record_attribute, _recorded_drinks
from backend.directional_retrieval import normalize_hint

OPS={"NONE","AFTER","BEFORE","NEXT","PREVIOUS","BETWEEN","NTH_AFTER","NTH_IN_SCOPE","AFTER_DATE","REVISIT","MULTI_VISIT","SIMILAR"}
ROLES=("anchor","target","end_anchor","related_event","background")
FIELDS={"location_setting":"setting","location_description":"setting","venue_setting":"setting","beverage":"drink","food":"dish","cost":"price","amount":"price","day":"date"}
ATTRS={"place_name","event_details","visit_identity","date","city","activity","experience","dish","drink","volume","price"}
CHINESE_DIGITS=str.maketrans("〇零一二三四五六七八九","00123456789")
def norm(x):
    return re.sub(r"[^\w\u3400-\u9fff]","",unicodedata.normalize("NFKC",str(x)).casefold().replace("臺","台"))
def norm_date(x):
    s=str(x).strip().translate(CHINESE_DIGITS)
    if m:=re.fullmatch(r"(\d{4})[年/-](\d{1,2})[月/-](\d{1,2})日?",s):
        try:return date(*map(int,m.groups())).isoformat()
        except ValueError:return s
    if m:=re.fullmatch(r"(\d{1,2})[月/-](\d{1,2})日?",s):return f"{int(m[1]):02}-{int(m[2]):02}"
    return s
def canonical(p):
    out=copy.deepcopy(p)
    for r in out["requests"]:
        for k in ROLES:r[k]=r.get(k) or []
        r["relation"]=dict(r["relation"])
        r["projection"]=sorted(set(r.get("projection") or []))
        for c in r.get("conditions",[]):
            c["field"]=FIELDS.get(c["field"],c["field"])
            v=c["value"]
            if c["field"]=="date":
                c["value"]=[norm_date(x) for x in v] if isinstance(v,list) else norm_date(v)
                if c["op"] in {"eq","partial"} and re.fullmatch(r"\d{2}-\d{2}",str(c["value"])):c["op"]="partial"
            if c["field"]=="price" and re.fullmatch(r"\d+(?:\.0+)?(?:元)?",str(v)):c["value"]=int(float(str(v).removesuffix("元")))
        # No conversion of intent, relation, role, binding, or actual conditions.
    return out
def semantic_text(s):
    # Only lexical orthography and common grammatical particles; no domain synonyms inferred.
    return norm(s).replace("買了","買").replace("喝了","喝").replace("吃了","吃").replace("看完","看").replace("逛完","逛").replace("走完","走").replace("之後","").removesuffix("後")
def tri_and(vals):
    return False if False in vals else None if None in vals else True
def tri_or(vals):
    return True if True in vals else None if None in vals else False
NEG=re.compile(r"沒有|沒去|沒吃|沒喝|未曾|未能|想要|原本想|差點|不確定|不知道|本來想|同行|朋友|小孩|孩子|別人|不是|沒點")
PERIODS={"清晨":(4,8),"晨間":(4,12),"早上":(5,12),"上午":(5,12),"中午":(11,14),"午後":(12,18),"下午":(12,18),"傍晚":(16,19),"晚上":(18,24),"晚間":(18,24),"當晚":(18,24)}
CITIES="台北 新北 基隆 桃園 新竹 苗栗 台中 彰化 南投 雲林 嘉義 台南 高雄 屏東 宜蘭 花蓮 台東 澎湖 金門 連江".split()
def note_match(e, cue):
    n=semantic_text(cue)
    if not n or len(n)<2:return None,"empty/short cue"
    for field in ("place_name","category","city"):
        if n==semantic_text(e.get(field,"")):return True,f"{field}: {e[field]}"
    for clause in re.split(r"[。！？；\n]",e.get("notes","")):
        if n in semantic_text(clause) and not NEG.search(clause):return True,"notes: "+clause
    return None,"literal support not established"
def source_match(e,cue):
    return note_match(e,cue)
def condition(e,trip,c):
    field,op,val=c["field"],c["op"],c["value"]
    if op=="not_required":return True,"not a requirement"
    if c.get("binding") or op=="next_day":return None,"visit-relative binding unsupported"
    if op=="any_of":
        if not isinstance(val,list) or not val:return None,"invalid OR"
        vals=[condition(e,trip,{**c,"op":"partial" if field=="date" and len(str(x))==5 else "eq" if field in {"date","city","price"} else "semantic","value":x}) for x in val]
        return tri_or([x[0] for x in vals])," OR ".join(x[1] for x in vals)
    if field=="date" and op in {"eq","partial"}:
        value=norm_date(val); day=e.get("date","")
        return ((day.endswith(value) if len(value)==5 else day==value) if day else None),f"date: {day}"
    if field=="trip_day" and op=="eq":
        try:return (date.fromisoformat(e["date"])-date.fromisoformat(trip["start_date"])).days+1==int(val),f"trip day: {e['date']} / {trip['start_date']}"
        except (KeyError,ValueError,TypeError):return None,"trip day unknown"
    if field=="city" and op in {"eq","semantic"}:
        return (norm(e["city"])==norm(val) if e.get("city") else None),f"city: {e.get('city','')}"
    if field=="time_of_day" and str(val) in PERIODS:
        try:
            hour=int(e["time"].split(":")[0]); low,high=PERIODS[str(val)]
            return low<=hour<high,f"time metadata: {e['time']} (conventional period)"
        except (ValueError,KeyError,AttributeError):return None,"time unknown"
    if c["role"]=="scope" and field=="activity":return None,"trip-wide activity predicate not established"
    if field=="trip_description":
        name=norm(trip.get("name","")); v=norm(val)
        if v and v in name:return True,"trip name: "+trip["name"]
        city=[x for x in CITIES if x in v]
        if len(city)==1 and re.fullmatch(r".*(?:行程|旅程|旅行|那趟)",str(val)):
            return None,"trip city is not established by event-level city alone"
        return None,"trip scope not established"
    if field=="price" and op=="eq":
        quote=_record_attribute("price",e)
        if not quote:return None,"no native monetary evidence"
        matches=re.findall(r"(?<!\d)(\d+(?:\.\d+)?)\s*元",quote)
        if len(matches)!=1 or re.search(r"每人|每份|每碗|一碗|同行|朋友|孩子",quote):return None,"ambiguous monetary attribution: "+quote
        try:return float(matches[0])==float(val),"price quote: "+quote
        except (ValueError,TypeError):return None,"price unit/value unknown"
    if field in {"drink","dish"} and op in {"eq","semantic"}:
        quote=_record_attribute(field,e)
        if quote and semantic_text(val) in semantic_text(quote) and not NEG.search(quote):
            return True,field+" quote: "+quote
        return None,field+" not established"
    if op=="graded":return None,"subjective degree has no calibrated predicate"
    if field in {"activity","experience","setting","location","place_name","category"} and op in {"eq","semantic"}:
        return note_match(e,val)
    return None,"unsupported predicate: "+field+"/"+op

def role_check(e,trip,r,role, *, scope=False, need_cue=True):
    cs=[c for c in r.get("conditions",[]) if c["role"]==role or scope and c["role"]=="scope"]
    traces=[]; tests=[]
    for c in cs:
        v,proof=condition(e,trip,c)
        traces.append({"event":e["id"],"role":c["role"],"condition":c,"state":v,"evidence":proof})
        if c.get("certainty")=="tentative":
            # Tentative is not a hard exclusion, but does not establish a fact.
            tests.append(True if v is True else None)
        else:tests.append(v)
    cues=r.get(role,[]) if role!="scope" else []
    # Only use clauses not already fully represented by a condition as additional cues.
    # Cues are literal evidence demands, not rank-derived entailment.
    if need_cue:
        for cue in cues:
            # The cue can be a broad request descriptor; avoid interpreting question words as facts.
            if re.fullmatch(r"(?:哪裡|哪一?處|哪些|哪一?站|行程|足跡|活動|地方|哪個片段|後續足跡|港邊景象|歇腳去處|那段行程|那天|當天)",cue):continue
            # A span that is itself a date or pure interrogative/ordinal phrase is not an activity.
            if re.fullmatch(r"[\d一二三四五六七八九十〇零年月日\s-]+",cue):continue
            if any(semantic_text(c["source"])==semantic_text(cue) for c in cs if c.get("source") and c["op"]!="not_required"):continue
            v,proof=source_match(e,cue);tests.append(v)
            traces.append({"event":e["id"],"role":role,"cue":cue,"state":v,"evidence":proof})
    return tri_and(tests),traces,bool(tests)

def support_check(r):
    if r.get("intent") not in {"identify","attribute","list"}:return "intent not implemented: "+str(r.get("intent"))
    if r.get("answer_unit") not in {"event","event_set","place","place_set"}:return "answer unit"
    op=r.get("relation",{}).get("operator")
    if op not in {"NONE","AFTER","BEFORE","NEXT","PREVIOUS","BETWEEN","NTH_AFTER","NTH_IN_SCOPE","AFTER_DATE"}:return "operator: "+str(op)
    if r.get("relation",{}).get("scope")=="cross_trip":return "cross-trip relation"
    if r.get("related_event") or r.get("relation_subject")=="target" and r.get("related_event"):return "related event/reverse projection"
    if r.get("visit_count") or any(c.get("binding") or c["op"]=="next_day" for c in r.get("conditions",[])):return "visit binding"
    if r.get("exclude_same_place") or (r.get("exclude_same_event") and op not in {"AFTER","BEFORE","NEXT","PREVIOUS","BETWEEN","NTH_AFTER"}):return "exclusion constraints"
    if r.get("scope_ref") or r.get("target_ref"):return "scope/target references"
    if op=="NONE" and (r.get("anchor") or r.get("end_anchor") or r.get("anchor_ref")):return "non-relational anchor"
    if op in {"AFTER","BEFORE","NEXT","PREVIOUS","BETWEEN","NTH_AFTER"} and not (r.get("anchor") or r.get("anchor_ref")):return "missing anchor"
    if op=="BETWEEN" and not r.get("end_anchor"):return "missing end anchor"
    if r.get("quantifier")=="nth" and op not in {"NTH_AFTER","NTH_IN_SCOPE"}:return "unresolved ordinal basis"
    if op in {"NTH_AFTER","NTH_IN_SCOPE"} and not isinstance(r.get("ordinal"),int):return "missing ordinal"
    if op=="NTH_AFTER" and r.get("ordinal_basis"):return "ordinal counting basis not normalized"
    if op=="NONE" and r.get("relation",{}).get("scope")=="same_day" and not any(c["field"]=="date" for c in r.get("conditions",[])):return "same-day scope unresolved"
    if op=="NONE" and r.get("relation",{}).get("scope")=="same_trip" and not any(c["field"]=="trip_description" for c in r.get("conditions",[])):return "trip scope unresolved"
    if any(c["role"] not in {"anchor","target","end_anchor","scope"} for c in r.get("conditions",[])):return "predicate role unsupported"
    if op=="NONE" and any(c["role"] in {"anchor","end_anchor"} for c in r.get("conditions",[])):return "non-relational anchor predicate"
    if op=="AFTER_DATE" and (r.get("end_anchor") or any(c["role"] in {"anchor","end_anchor"} and not (c["role"]=="anchor" and c["field"]=="date" and c["op"]=="eq") for c in r.get("conditions",[]))):return "calendar boundary has non-date event conditions"
    if op=="AFTER_DATE" and r.get("anchor") and not all(re.fullmatch(r"[\d年月日一二三四五六七八九十〇零\s-]+",x) for x in r["anchor"]):return "calendar boundary also has an event cue"
    if op!="BETWEEN" and (r.get("end_anchor") or any(c["role"]=="end_anchor" for c in r.get("conditions",[]))):return "unexpected end boundary"
    if op=="NTH_IN_SCOPE" and r.get("anchor"):return "ordinal scope has event anchor"
    if r.get("relation_subject")=="target" and r.get("related_event"):return "reverse projection"
    if not r.get("projection") or set(r["projection"])-ATTRS:return "projection unsupported: "+str(r.get("projection"))
    return None
def result(status,ids=(),candidates=(),**extra):
    return dict(status=status,ids=list(dict.fromkeys(ids)),candidates=list(dict.fromkeys(candidates)),**extra)
class Engine:
    def __init__(self,corpus,rank,k=5,hops=8):
        self.events={e["id"]:e for e in corpus["events"]};self.trips={t["id"]:t for t in corpus["trips"]}
        self.edges={(e["from_id"],e["to_id"]) for e in corpus["edges"]}
        self.by_trip=defaultdict(list)
        for e in corpus["events"]:
            t=self.trips.get(e["trip_id"])
            if t and t["owner_id"]==e["owner_id"]:self.by_trip[e["trip_id"]].append(e)
        for v in self.by_trip.values():v.sort(key=lambda x:x["position"])
        self.rank=rank;self.k=k;self.hops=hops
    def ordered(self,owner,rows,cues):
        if not cues:return list(rows)
        ranked=self.rank(owner," ".join(cues),list(rows))
        lookup={e["id"]:e for e in rows}
        return [lookup[id] for id in dict.fromkeys([*ranked,*lookup]) if id in lookup]
    def path(self,a,b):
        if a["trip_id"]!=b["trip_id"] or a["owner_id"]!=b["owner_id"]:return None
        seq=self.by_trip[a["trip_id"]]
        lo,hi=sorted([a["position"],b["position"]])
        p=[e for e in seq if lo<=e["position"]<=hi]
        if [e["position"] for e in p]!=list(range(lo,hi+1)):return None
        ids=[e["id"] for e in p]
        return {"ids":ids if a["position"]<=b["position"] else ids[::-1],"source":"NEXT" if all(x in self.edges for x in zip(ids,ids[1:])) else "position","trip_id":a["trip_id"],"trip_version":self.trips[a["trip_id"]].get("version"),"versions":[e.get("version") for e in (p if a["position"]<=b["position"] else p[::-1])]}
    def run_request(self,owner,r,previous):
        reason=support_check(r)
        if reason:return result("unsupported",reason=reason)
        op=r["relation"]["operator"]; scope=r["relation"]["scope"]; quant=r["quantifier"]
        pool=[e for seq in self.by_trip.values() for e in seq if e["owner_id"]==owner]
        traces=[]; paths=[]; projections={}; anchor_ids=[]; candidates=[]; incomplete=False
        def check(e,role,scope_=False,need=True):
            v,t,n=role_check(e,self.trips[e["trip_id"]],r,role,scope=scope_,need_cue=need);traces.extend(t);return v,n
        def branch(rows,anchor=None,end=None):
            nonlocal incomplete
            chosen=[]; weak=[]; truncated=False
            if anchor:
                if op in {"NEXT","PREVIOUS"}:rows=rows[:1]
                elif op=="NTH_AFTER":
                    n=r["ordinal"];rows=rows[n-1:n] if 1<=n<=self.hops else [];truncated=n>self.hops
                else:
                    if len(rows)>self.hops:truncated=True
                    rows=rows[:self.hops]
                if scope=="same_day":rows=[e for e in rows if e["date"]==anchor["date"]]
            if op=="NTH_IN_SCOPE":
                grouped=defaultdict(list)
                for e in rows:
                    val,_=check(e,"scope",need=False)
                    if val is True:grouped[e["trip_id"]].append(e)
                    elif val is None:truncated=True
                rows=[v[r["ordinal"]-1] for v in grouped.values() if 0<r["ordinal"]<=len(v)]
            for e in rows:
                proof=self.path(anchor,e) if anchor else None
                if anchor and proof is None:truncated=True;continue
                if end:
                    tail=self.path(e,end)
                    if tail is None:truncated=True;continue
                    proof={**proof,"end":tail}
                v,n=check(e,"target",scope_=True)
                # Without a relation/selector, no cue or condition is not evidence.
                if not n and op=="NONE":v=None
                if v is True:
                    chosen.append(e)
                    if proof:paths.append(proof)
                    if quant=="first":break
                elif v is None:
                    weak.append(e)
                    if quant=="first":truncated=True
            if weak or truncated:incomplete=True
            return chosen,weak
        branches=[]
        if op in {"NONE","NTH_IN_SCOPE","AFTER_DATE"}:
            rows=pool
            if op=="AFTER_DATE":
                dates=[norm_date(c["value"]) for c in r["conditions"] if c["role"] in {"anchor","scope"} and c["field"]=="date" and c["op"]=="eq"]
                if len(set(dates))!=1 or len(dates[0])!=10:return result("unsupported",reason="calendar boundary not unique")
                rows=[e for e in pool if e["date"]>dates[0]]
            branches.append(branch(rows))
        else:
            if r.get("anchor_ref"):
                m=re.fullmatch(r"request_(\d+)_target",r["anchor_ref"])
                if not m or int(m[1])>len(previous):return result("unsupported",reason="reference")
                p=previous[int(m[1])-1]
                if len(p.get("located",[]))!=1 or p["status"] not in {"answered","missing_fact"}:return result("needs_clarification",reason="dependent event unresolved")
                strong=[self.events[p["located"][0]]];weak=[]
            else:
                strong=[];weak=[]
                exact_names={norm(cue) for cue in r.get("anchor",[]) if any(norm(cue)==norm(e["place_name"]) for e in pool)}
                for e in pool:
                    if exact_names and norm(e["place_name"]) not in exact_names:continue
                    v,n=check(e,"anchor")
                    if v is True and n:strong.append(e)
                    elif v is not False:weak.append(e)
                # Scope conditions apply to target or overall window, not silently to anchor.
            ranked=self.ordered(owner,strong+weak,r.get("anchor",[]))
            ranked_anchor=ranked[:self.k]
            anchor_ids=[e["id"] for e in ranked_anchor]
            if not strong:
                return result("needs_clarification",candidates=anchor_ids,role="anchor",evidence=traces,anchor_candidates=anchor_ids)
            if any(e["id"] not in {a["id"] for a in strong} for e in ranked[:self.k]) and len(strong)>1:return result("needs_clarification",candidates=anchor_ids,role="anchor",reason="unresolved ranked anchor alternatives",evidence=traces)
            if len(strong)>self.k:return result("needs_clarification",candidates=anchor_ids,role="anchor",reason="anchor cap",evidence=traces)
            # Explore verified anchors; unknown anchors remain visible, never used as proof.
            for a in self.ordered(owner,strong,r.get("anchor",[]))[:self.k]:
                seq=self.by_trip[a["trip_id"]]
                rows=[e for e in seq if e["position"]>a["position"]] if op not in {"BEFORE","PREVIOUS"} else [e for e in reversed(seq) if e["position"]<a["position"]]
                if op=="BETWEEN":
                    ends=[]
                    for e in rows:
                        exact_ends={norm(cue) for cue in r.get("end_anchor",[]) if any(norm(cue)==norm(z["place_name"]) for z in rows)}
                        if exact_ends and norm(e["place_name"]) not in exact_ends:continue
                        v,n=check(e,"end_anchor")
                        if v is True and n:ends.append(e)
                    if len(ends)!=1:return result("needs_clarification",candidates=[e["id"] for e in ends[:self.k]],role="end_anchor",reason="end boundary not unique",evidence=traces)
                    end=ends[0]
                    branches.append(branch([e for e in rows if e["position"]<end["position"]],a,end))
                else:branches.append(branch(rows,a))
        sets=[{e["id"] for e in a} for a,_ in branches]
        selected=[self.events[i] for i in sorted(set.union(*sets))] if sets else []
        weakrows={e["id"]:e for _,b in branches for e in b}
        ranked=self.ordered(owner,selected+list(weakrows.values()),r.get("target",[]))
        candidates=[e["id"] for e in ranked[:self.k]]
        extra=dict(evidence=traces,paths=paths,anchor_candidates=anchor_ids,located=[e["id"] for e in selected],role="target")
        if not selected:return result("insufficient_evidence",candidates=candidates,**extra)
        if op not in {"NONE","NTH_IN_SCOPE","AFTER_DATE"} and any(e["id"] not in {a["id"] for a in strong} for e in ranked_anchor):return result("needs_clarification",candidates=anchor_ids,reason="ranked anchor not verified",role="anchor",evidence=traces,paths=paths,located=[e["id"] for e in selected])
        if len({tuple(sorted(s)) for s in sets})>1:return result("needs_clarification",candidates=candidates,reason="anchor branches disagree",**extra)
        is_set=r["answer_unit"] in {"event_set","place_set"} or quant=="all" or r["intent"]=="list"
        if r["answer_unit"]=="place_set" and len({e.get("place_id") or e["id"] for e in selected})!=len(selected):return result("needs_clarification",candidates=candidates,reason="place-set identity collapse not implemented",**extra)
        if not is_set and len(selected)!=1:return result("needs_clarification",candidates=candidates,reason="multiple visits",**extra)
        if incomplete:return result("needs_clarification",candidates=candidates,reason="unverified candidates or truncated coverage",**extra)
        for e in selected:
            facts={}
            for field in r["projection"]:
                if field in {"event_details","visit_identity"}:facts[field]=e["id"]
                elif field=="place_name":facts[field]=e["place_name"]
                else:
                    v=_record_attribute(field,e)
                    if v:facts[field]=v
            projections[e["id"]]=facts
        if any(len(v)!=len(r["projection"]) for v in projections.values()):return result("missing_fact",candidates=candidates,projections=projections,**extra)
        return result("answered",ids=[e["id"] for e in selected],candidates=candidates,projections=projections,**extra)
    def execute(self,owner,plans):
        readings=[]
        for p in plans:
            rows=[]
            for r in p["requests"]:rows.append(self.run_request(owner,r,rows))
            readings.append(rows)
        if not readings:return result("unsupported",reason="no plan")
        if any(any(x["status"]!="answered" for x in rs) for rs in readings):
            status="unsupported" if all(any(x["status"]=="unsupported" for x in rs) for rs in readings) else "needs_clarification" if len(readings)>1 or any(x["status"]=="needs_clarification" for rs in readings for x in rs) else "missing_fact" if any(x["status"]=="missing_fact" for rs in readings for x in rs) else "insufficient_evidence"
            return result(status,candidates=[i for rs in readings for x in rs for i in x["candidates"]][:self.k],readings=readings)
        sets=[set(i for x in rs for i in x["ids"]) for rs in readings]
        signatures=[[(x["ids"],x.get("projections",{})) for x in rs] for rs in readings]
        if any(s!=sets[0] for s in sets) or any(x!=signatures[0] for x in signatures):return result("needs_clarification",readings=readings,reason="interpretations disagree")
        return result("answered",ids=sorted(sets[0]),candidates=sorted(sets[0]),readings=readings)
