"""Configuration C: compact, source-grounded response with bounded optional verification.
No model calls, no evaluation labels, no new ranker. Shared date grammar available to all methods.
"""
from pathlib import Path
import sys,re,datetime
from typing import Literal
H=Path(__file__).resolve().parent;B=H.parent
sys.path.insert(0,str(B/"answer-decision-frozen-v1"))
from interface import valid_refs,ShortSources
from adaptive import number,DNUM,date_matches,MONEY,public_packet,PROMPT as BASE
from simple import Strict,Response,checked,result
from replay_links import link_parts
from decision import Ordinal

DATE=re.compile(r"(?:(?P<y>"+DNUM+r")\s*年\s*)?(?P<m>"+DNUM+r")\s*月\s*(?P<d>"+DNUM+r")\s*[日號]")
ORD=re.compile(r"第\s*("+DNUM+r")\s*(?:個\s*)?(?:停留點|停靠點|站|筆|處|次)")
# Surface grammar only; retain original character spans, no query rewrite.
def dates(q):
    out=[]
    for m in DATE.finditer(q):
        y=number(m["y"]) if m["y"] else None;mo=number(m["m"]);day=number(m["d"])
        try:
            datetime.date(y or 2000,mo,day)
            if y is not None and not 1900<=y<=2100:continue
            out.append({"span":m[0],"value":f"{y:04d}-{mo:02d}-{day:02d}" if y else f"{mo:02d}-{day:02d}","start":m.start(),"end":m.end()})
        except (ValueError,TypeError):continue
    return out
def ordinals(q):return [(m[0],number(m[1])) for m in ORD.finditer(q)]
def shared_pools(q,ranked,events,trips,k=10):
    # Same reservation and fill algorithm as adaptive.pools; only date grammar differs.
    assert len(ranked)==len(events) and set(ranked)=={e["id"] for e in events}
    ds=[{k:v for k,v in x.items() if k in {"span","value"}} for x in dates(q)]
    ts=[t["id"] for t in trips if len(t["name"])>=3 and t["name"] in q]
    keep={e["id"] for e in events if any(date_matches(e["date"],x["value"]) for x in ds) or e["trip_id"] in ts}
    reserved=[i for i in ranked if i in keep]
    return ranked[:k],list(dict.fromkeys(reserved+ranked))[:k],{"dates":ds,"trips":ts,"reserved":reserved,"truncated":len(reserved)>k}
class Branch(Strict):
    assumption:str
    response:Response
    ordinals:list[Ordinal]
class Refutation(Strict):
    query_span:str
    field:Literal["city","place_name"]
    asserted_value:str
    actual_value:str
    source_ids:list[str]
class Gap(Strict):
    query_span:str
    source_ids:list[str]
class Compact(Strict):
    action:Literal["answer","correct_premise","conditional","clarify","missing_fact","insufficient"]
    response:Response
    ordinals:list[Ordinal]
    alternatives:list[Branch]
    refutation:Refutation|None
    gap:Gap|None
PROMPT=BASE+"""
補充：輸出 Compact。一般問題 action=answer，response沿用原短回答；ordinals及alternatives填空列表，refutation及gap填null。不要為每題生成完整解讀樹、必要條件清單或信心分數。
辨認多次事件不等於答案有歧義：若所問值相同且有充分證據，可回答共同值，不能宣稱未核對的所有候選皆一致。回憶線索可以相容但請保留原文差異。只在可能答案不同且影響問題時才澄清或提出最多兩個條件答案；每個選項獨立引用來源、檢查必要關係。conditional主response須needs_clarification且parts空；alternatives各自supported_proposal。
錯誤前提若有明確反證，action=correct_premise，response=supported_proposal；refutation只用原問題逐字片段、原主張值、實際city或place_name與對應metadata來源。全日或旅程更正必須核對完整宣告範圍，不把使用者錯誤敘述當必須支持的條件。若無法用此欄位驗證反證，僅提供有界澄清，不猜。
已定位但未記載所問屬性：action=missing_fact，response=missing_fact且parts空；gap包含原問句所問資訊片段與所有已核對事件的完整notes來源。只說已核對記錄未記載，不宣稱實際不存在。若確認哪次仍不會補足資訊，不要為此追問。檢索不足用insufficient並說明需要哪段資訊。clarify只問能改變答案的線索。
所有答案的明示日期/金額、時間方向、關係與集合範圍均須按原規則提交check。明示序數（第幾站、第三個停留點等）另用ordinals，event_id必須是該回答目標，reference_id是起點，count是原句數字，include_reference說明是否將起點算入；條件式第幾個不能以連續站序冒充。若資料或關係未能核對，不強答。不同條件選項不能互借證據。使用短來源ID，禁止以問題本身或候選相似度當證據。
"""
def fail(reason,details=None):
    return result("needs_clarification",reason=reason,verification=details or [],public={"status":"needs_clarification","answer_event_ids":[],"clarification":"目前還無法核對完整答案。你可以補充想查的日期、起點或那段行程嗎？","clarification_origin":"validator_fallback"})
def norm(s):return re.sub(r"\s+","",str(s)).replace("台","臺")
def all_ids(b):
    return [i for p in b.parts for i in p.target_source_ids+p.context_source_ids]
def base_verify(b,os,q,src,engine,owner):
    if b.status!="supported_proposal" or not b.parts:return fail("answer requires parts")
    ids=list(dict.fromkeys(all_ids(b)));refs=valid_refs(src,ids,engine,owner)
    if not refs:return fail("invalid or stale citation")
    linked,_=link_parts(b,src);r=checked(linked,q,src,engine,owner)
    if r["status"]!="supported_proposal":return fail(r.get("reason","base verification failed"))
    checks=[c for p in linked.parts for c in p.checks]
    issues=[];events={z["event"] for z in refs}
    for dt in dates(q):
        if not any(c.kind=="date" and dt["span"] in c.query_span and c.event_id in events and date_matches(engine.events[c.event_id]["date"],dt["value"]) for c in checks):issues.append("missing explicit date check: "+dt["span"])
    for m in MONEY.finditer(q):
        n=number(m[1])
        def matches(c):
            try:return c.kind=="price" and m[0] in c.query_span and float(c.value)==n
            except (ValueError,TypeError):return False
        if not any(matches(c) for c in checks):issues.append("missing explicit expense check: "+m[0])
    literals=ordinals(q)
    for o in os:
        a=engine.events.get(o.reference_id);z=engine.events.get(o.event_id)
        if (o.query_span not in q or not any(span in o.query_span and n==o.count for span,n in literals)
            or o.count<1 or not a or not z or not {o.reference_id,o.event_id}<=events
            or o.event_id not in r["ids"] or a["trip_id"]!=z["trip_id"] or a["owner_id"]!=owner or z["owner_id"]!=owner):
            issues.append("ordinal literal/endpoint/target mismatch");continue
        delta=(z["position"]-a["position"])*(1 if o.direction=="after" else -1)
        expect=o.count-int(o.include_reference)
        path=engine.path(a,z) if a["id"]!=z["id"] else None
        if delta!=expect or (a["id"]!=z["id"] and (not path or path["source"]!="NEXT" or not set(path["ids"])<=set(src.events))):
            issues.append("ordinal position or NEXT chain mismatch")
    for span,n in literals:
        if not any(span in o.query_span and o.count==n for o in os):issues.append("missing ordinal check: "+span)
    # Simple explicit adjacent syntax, not a semantic classifier.
    for m in re.finditer(r"下一站|上一站",q):
        expected="next" if m[0]=="下一站" else "previous"
        if not any(c.kind==expected and m[0] in c.query_span and c.event_id in r["ids"] for c in checks):issues.append("missing adjacent check: "+m[0])
    if issues:return fail("explicit verification failed",issues)
    r["verification"]={"source_verified":True,"declared_checks":len(checks),"ordinal_checks":len(os),"semantic_entailment":"not_independently_verified","coverage":r.get("coverage")}
    return r
def accept_answer(r,action,extra=None):
    return {**r,"action":action,"public":{"status":r["status"],"action":action,"answer_event_ids":r["ids"],"parts":r["parts"],**(extra or {})}}
def decide(obj,q,src,engine,owner):
    b=obj.response;a=obj.action
    if obj.alternatives and a!="conditional" or obj.refutation is not None and a!="correct_premise" or obj.gap is not None and a!="missing_fact":
        return fail("incompatible optional fields")
    if a in {"answer","correct_premise"}:
        r=base_verify(b,obj.ordinals,q,src,engine,owner)
        if r["status"]!="supported_proposal":return r
        if a=="answer":return accept_answer(r,a)
        f=obj.refutation
        if f is None or not f.query_span or f.query_span not in q or not f.asserted_value or f.asserted_value not in f.query_span or not f.actual_value or norm(f.asserted_value)==norm(f.actual_value):return fail("missing literal refutation")
        refs=valid_refs(src,f.source_ids,engine,owner)
        if not refs or any(x["field"]!=f.field or norm(x["quote"])!=norm(f.actual_value) for x in refs):return fail("metadata does not contradict premise")
        proof_events={x["event"] for x in refs}
        if not proof_events<=set(src.events) or not set(r["ids"])<=proof_events:return fail("correction target not supported")
        if not set(f.source_ids)<=set(all_ids(b)):return fail("correction proof not cited")
        if not all(norm(f.actual_value) in norm(p["answer"]) for p in r["parts"]):return fail("correction answer/proof value mismatch")
        # Explicit dates require all matching records when asserting a correction about that date.
        universe=[e for e in engine.events.values() if e["owner_id"]==owner]
        for dt in dates(q):
            required={e["id"] for e in universe if date_matches(e["date"],dt["value"])}
            if not required or not required<=proof_events:return fail("date correction scope not closed")
        if b.collection_scope in {"day","trip","owner"}:
            scope={e["id"] for e in universe if b.collection_scope=="owner" or b.collection_scope=="trip" and e["trip_id"]==b.scope_value or b.collection_scope=="day" and date_matches(e["date"],b.scope_value)}
            if not scope or not scope<=proof_events:return fail("correction scope not fully cited")
        return accept_answer(r,a,{"refutation":refs,"notice":"更正限於所引用手記及已核對範圍。"})
    if b.parts or obj.ordinals:return fail("nonanswer includes unpublished answer")
    if a=="conditional":
        if b.status!="needs_clarification" or not 1<=len(obj.alternatives)<=2:return fail("invalid alternatives")
        options=[]
        for v in obj.alternatives:
            r=base_verify(v.response,v.ordinals,q,src,engine,owner)
            if r["status"]!="supported_proposal" or not v.assumption.strip():return fail("alternative failed independent checks")
            options.append({"assumption":v.assumption,"ids":r["ids"],"parts":r["parts"],"verification":r["verification"]})
        return result("needs_clarification",action=a,public={"status":"needs_clarification","action":a,"answer_event_ids":[],"conditional_options":options,"clarification":b.clarification or "你指的是哪一種情況？"})
    if a=="missing_fact":
        g=obj.gap
        if b.status!="missing_fact" or not g or not g.query_span or g.query_span not in q:return fail("invalid missing fact")
        refs=valid_refs(src,g.source_ids,engine,owner)
        if not refs:return fail("missing fact without source")
        ids={x["event"] for x in refs}
        for eid in ids:
            notes={sid for sid,x in src.refs.items() if x["event"]==eid and x["field"]=="notes"}
            if not notes or not notes<=set(g.source_ids):return fail("missing fact requires full cited notes")
        if any(not any(date_matches(engine.events[i]["date"],dt["value"]) for i in ids) for dt in dates(q)):return fail("missing fact date mismatch")
        return result("missing_fact",action=a,public={"status":"missing_fact","action":a,"answer_event_ids":[],"reviewed_event_ids":sorted(ids),"sources":refs,"requested_span":g.query_span,"notice":"已核對的這些紀錄未記載所問資訊；不代表其他未核對紀錄或實際情況。","semantic_absence":"model_judgment_not_independent_proof"})
    expected={"clarify":"needs_clarification","insufficient":"insufficient_evidence"}.get(a)
    if b.status!=expected:return fail("disposition mismatch")
    return result(expected,action=a,public={"status":expected,"action":a,"answer_event_ids":[],"clarification":b.clarification or "目前紀錄不足以確認；可以補充日期或行程線索嗎？"})
