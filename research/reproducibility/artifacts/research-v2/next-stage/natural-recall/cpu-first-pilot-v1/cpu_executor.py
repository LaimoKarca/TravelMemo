"""CPU-first research prototype. No gold, NLI, network or paid API in execution."""
from pathlib import Path
import sys, re, json, copy, hashlib, collections, datetime
H=Path(__file__).resolve().parent; B=H.parent; OLD=B/"query-understanding-evidence-v1"
sys.path.insert(0,str(OLD))
from prepare import Engine,TemporalRecall,canonical,eligible,packet_row,verify,load,lines,sha,norm,semantic_text,K,HOPS
import evidence_executor as ev
SUP,CON,UNK=ev.SUP,ev.CON,ev.UNK
ATTRIBUTION=re.compile(r"(?:替|幫|代|為|給|送給|帶給|買給)(?:了)?(?:我的?|他們的?|她們的?)?(?:同事|同學|家人|親友|友人|朋友|孩子|小孩|爸媽|父母|客人|別人|他人|伴侶|男友|女友)")
NUM="[0-9零〇一二兩三四五六七八九十百千]+"
EXP=re.compile(r"(?:花費|花了|付了|支付|結帳|共花|總共花)(?:了)?(?:新[台臺]幣)?\s*("+NUM+r")\s*元")
def safe(s):return ev.safe(s) and not ATTRIBUTION.search(s)
def write(n,v):(H/n).write_text(json.dumps(v,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
def expense(s):
    m=EXP.fullmatch(s.strip())
    return ev.chinese_number(m[1]) if m else None
def index_event(e):
    rows=[]
    for m in re.finditer(r"[^。；！？\n]+",e["notes"]):
        s=m[0]
        rows.append({"start":m.start(),"end":m.end(),"quote":s,"safe":safe(s)})
    amounts=[]
    for c in rows:
        if not c["safe"] or re.search("每人|每份|每杯|每碗|約|大概|原價",c["quote"]):continue
        for m in EXP.finditer(c["quote"]):
            n=ev.chinese_number(m[1])
            if n is not None:amounts.append({"value":n,"quote":m[0],"start":c["start"]+m.start(),"end":c["start"]+m.end()})
    return {"owner":e["owner_id"],"event":e["id"],"version":e["version"],"source_sha":hashlib.sha256(e["notes"].encode()).hexdigest(),"clauses":rows,"expenses":amounts}
def make_atoms(r):
    atoms=[]; log=[]
    for c in r.get("conditions",[]):
        x={**c,"kind":"condition"}
        atoms.append(x)
    for role in ("anchor","target","related"):
        key="related_event" if role=="related" else role
        for cue in r.get(key,[]):
            match=[a for a in atoms if a["role"]==role and semantic_text(a.get("source",""))==semantic_text(cue) and a["op"]!="not_required" and not a.get("binding")]
            # Exact same source, or explicit event expenditure with the same numeric value.
            # Do not merge a bare price/fee, per-item price, attribution or tentative clue.
            n=expense(cue)
            if n is not None:
                match += [a for a in atoms if a["role"]==role and a.get("field")=="price" and a["op"]=="eq" and a.get("certainty")=="asserted" and not a.get("binding") and str(a["value"])==str(n) and a.get("source","") and a["source"] in cue]
            if match:
                a=match[0];a.setdefault("also_cue",[]).append(cue)
                log.append({"role":role,"cue":cue,"condition":copy.deepcopy(a),"rule":"same_source_or_explicit_event_expense"})
            else:atoms.append({"role":role,"kind":"cue","value":cue,"source":cue,"certainty":"asserted"})
    for i,a in enumerate(atoms):a["atom"]=f"a{i+1}"
    return atoms,log
def compile_r(r):
    op=r["relation"]["operator"];quant=r["quantifier"]
    if op not in {"NONE","AFTER","BEFORE","NEXT","PREVIOUS","MULTI_VISIT"}:return None,"unsupported operator"
    if r["intent"] not in {"identify","attribute","list","verify","compare"}:return None,"unsupported intent"
    if r["answer_unit"] not in {"event","event_set","place","place_set"}:return None,"unsupported unit"
    if r.get("ordinal") is not None or r.get("ordinal_basis") or r.get("end_anchor") or r.get("target_ref") or r.get("scope_ref") or r.get("exclude_same_place"):return None,"unsupported extra operation"
    if r["relation"]["scope"] not in {"unspecified","same_day","same_trip"} or quant not in {"unspecified","first","all"}:return None,"unsupported scope/quantifier"
    if r.get("exclude_same_event") and op=="NONE":return None,"unbound exclusion"
    if r.get("relation_subject")=="target" and op not in {"AFTER","BEFORE"}:return None,"unsupported reverse relation"
    reverse=bool(r.get("relation_subject")=="target" and r.get("related_event"))
    if r.get("related_event") and not reverse:return None,"unbound related role"
    if op=="NONE" and (r.get("anchor") or r.get("anchor_ref")):return None,"nonrelational anchor"
    if op not in {"NONE","MULTI_VISIT"} and not (r.get("anchor") or r.get("anchor_ref") or reverse):return None,"missing anchor"
    if op=="MULTI_VISIT" and (r.get("visit_count")!=2 or r["intent"]!="compare" or quant!="all"):return None,"only two-visit comparison"
    if r["intent"]=="verify" and (op!="NONE" or r["projection"]!=["premise_consistency"] or not r["conditions"]):return None,"unsupported verification shape"
    if r["intent"]=="compare" and op!="MULTI_VISIT":return None,"unimplemented compare"
    if r.get("visit_count") and op!="MULTI_VISIT" and not reverse:return None,"unbound visit count"
    if any(c.get("binding") for c in r["conditions"]) and op!="MULTI_VISIT":return None,"unbound visit binding"
    if any(c["role"] not in {"scope","anchor","target","related"} for c in r["conditions"]):return None,"unsupported role"
    if r["intent"]!="verify" and any(c["certainty"]!="asserted" for c in r["conditions"]):return None,"tentative query not verification"
    if not r["projection"] or set(r["projection"])-{"place_name","event_details","visit_identity","date","city","activity","experience","dish","drink","volume","price","premise_consistency"}:return None,"unsupported projection"
    if "premise_consistency" in r["projection"] and r["intent"]!="verify":return None,"unbound verification"
    if op=="NONE" and r["relation"]["scope"]=="same_day" and not any(c["field"]=="date" for c in r["conditions"]):return None,"unbound day"
    if op=="NONE" and r["relation"]["scope"]=="same_trip" and not any(c["field"]=="trip_description" and c["role"]=="scope" for c in r["conditions"]):return None,"unbound trip"
    atoms,log=make_atoms(r)
    if op=="NONE" and not any(a["role"] in {"target","scope"} for a in atoms):return None,"no direct query predicate"
    return {"request":r,"atoms":atoms,"log":log,"op":op,"scope":r["relation"]["scope"],"quantifier":quant,"projection":r["projection"],"reverse":reverse},None
def result(status,ids=(),**kw):return {"status":status,"ids":list(ids),**kw}
class Pilot:
    def __init__(self,corpus,rank):
        self.engine=Engine(corpus,lambda *x:[],K,HOPS);self.rank=rank
        self.index={i:index_event(e) for i,e in self.engine.events.items()}
    def proof(self,a,e,packet):
        if a["atom"] in packet["hard"]:
            return ev.local(a,packet)
        if a.get("op")=="not_required":return ev.proof(SUP,provider="contract",reason="optional")
        idx=self.index[e["id"]]
        assert idx["version"]==e["version"] and idx["owner"]==e["owner_id"] and idx["source_sha"]==hashlib.sha256(e["notes"].encode()).hexdigest()
        if a.get("field")=="price" and a.get("op")=="eq":
            v=idx["expenses"]
            if len(v)==1:
                try:
                    n=float(a["value"])
                    if n.is_integer() and n>=0:return ev.proof(SUP if v[0]["value"]==n else CON,v[0]["quote"],provider="indexed_expense",reason="explicit unique event expenditure")
                except (ValueError,TypeError):pass
            return ev.proof(UNK,reason="no unique indexed expenditure")
        if a.get("op")=="graded":return ev.proof(UNK,reason="no calibrated degree predicate")
        if a.get("op")=="any_of":
            if not isinstance(a["value"],list):return ev.proof(UNK,reason="invalid OR")
            vv=[self.proof({**a,"op":"semantic","value":x},e,packet) for x in a["value"]]
            return next((v for v in vv if v["state"]==SUP),ev.proof(UNK,reason="OR not established"))
        # Preserve actor safeguards; evaluate only safe clauses, never fabricate synonyms.
        p={**packet,"notes":"。".join(c["quote"] for c in idx["clauses"] if c["safe"])}
        v=ev.local(a,p)
        if v["state"]==SUP and v.get("quote") and v["quote"] not in e["notes"]:return ev.proof(UNK,reason="quote not exact")
        return v
    def evaluate(self,e,atoms,role):
        packet=packet_row(e,atoms,role,self.engine)
        xs=[{"atom":a,**self.proof(a,e,packet)} for a in atoms if a["role"] in {role,"scope"}]
        states=[x["state"] for x in xs]
        state=CON if CON in states else UNK if UNK in states else SUP
        if role=="anchor" and not any(x["atom"]["role"]==role for x in xs):state=UNK
        partial=state==UNK and any(x["state"]==SUP and x["atom"]["role"]==role and (x["atom"]["kind"]=="cue" or x["atom"].get("field") in {"drink","dish","activity","experience","price"}) for x in xs)
        return {"event":e["id"],"state":state,"partial":partial,"items":xs}
    def project(self,e,r):
        fields=r["projection"]
        if r["intent"]=="verify":return {"premise_consistency":{"value":"record supports all checked clues","source_event":e["id"]}}
        p={**e,"notes":"。".join(c["quote"] for c in self.index[e["id"]]["clauses"] if c["safe"])}
        v=ev.projected(p,fields)
        return {k:x for k,x in v.items() if x["field"]!="notes" or x["quote"] in e["notes"]}
    def select(self,rows,r,complete_scope=True):
        good=[e for e,t in rows if t["state"]==SUP];weak=[e for e,t in rows if t["partial"]]
        ids=[e["id"] for e in good];facts={e["id"]:self.project(e,r) for e in good}
        is_set=r["answer_unit"] in {"event_set","place_set"} or r["quantifier"]=="all" or r["intent"]=="list"
        if is_set and (not complete_scope or any(t["state"]==UNK for _,t in rows)):
            return result("needs_clarification",located=ids,facts=facts,reason="set coverage incomplete; unknown is not false")
        if not good:return result("needs_clarification" if weak else "insufficient_evidence",located=ids)
        if not is_set and (len(good)!=1 or weak or not complete_scope):
            return result("needs_clarification",located=ids,reason="competing or unreviewed candidates")
        if r["answer_unit"]=="place_set" and len({e.get("place_id") or e["id"] for e in good})!=len(good):return result("needs_clarification",located=ids,reason="place identity collapse")
        if any(len(x)!=len(r["projection"]) for x in facts.values()):return result("missing_fact",located=ids,facts=facts)
        return result("supported_proposal",ids,located=ids,facts=facts)
    def execute_request(self,owner,c,previous):
        r=c["request"];op=c["op"];atoms=c["atoms"];quant=c["quantifier"]
        pool=[e for e in self.engine.events.values() if e["owner_id"]==owner]
        # Verification tentative city is a claim to check, not an exclusion before retrieval.
        def candidates(role,aa,full=False):
            eligible_rows=[e for e in pool if eligible(e,[a for a in aa if a.get("certainty")!="tentative"],role,self.engine)]
            cues=[str(a["value"]) for a in aa if a["role"]==role and a.get("field") not in {"date","time_of_day","trip_day","city","relative_date"}]
            if full or not cues or not eligible_rows:return eligible_rows,True
            ranked=self.rank(owner," ".join(dict.fromkeys(cues)),eligible_rows)
            return [self.engine.events[i] for i in ranked[:K]],len(ranked[:K])==len(eligible_rows)
        def eval_rows(rows,aa,role):return [(e,self.evaluate(e,aa,role)) for e in rows]
        if op=="MULTI_VISIT":
            # Two visits, first date and relative next-day second date; other bindings fail closed.
            a1=[a for a in atoms if a.get("binding")=="visit_1"]
            a2=[a for a in atoms if a.get("binding")=="visit_2"]
            common=[a for a in atoms if not a.get("binding")]
            rel=[a for a in a2 if a.get("op")=="next_day" and a.get("field")=="relative_date"]
            if len(rel)!=1 or not a1 or any(a.get("binding") not in {None,"visit_1","visit_2"} for a in atoms):return result("unsupported",reason="visit binding shape")
            aa=common+a1;rows,_=candidates("target",aa,True);first=eval_rows(rows,aa,"target")
            groups=[];trace=[{"visit":1,"rows":[t for _,t in first]}]
            for e,t in first:
                if t["state"]!=SUP:continue
                day=(datetime.date.fromisoformat(e["date"])+datetime.timedelta(days=1)).isoformat()
                bb=common+[a for a in a2 if a is not rel[0]]+[{**rel[0],"field":"date","op":"eq","value":day}]
                second,_=candidates("target",bb,True);rr=eval_rows([x for x in second if x["id"]!=e["id"]],bb,"target")
                trace.append({"visit":2,"first":e["id"],"rows":[t for _,t in rr]})
                for f,u in rr:
                    if u["state"]==SUP:groups.append([e,f])
            # Unknown eligible visits prevent asserting complete pair identity.
            if len(groups)!=1 or any(t["state"]==UNK for _,t in first) or any(t["state"]==UNK for z in trace[1:] for t in z["rows"]):return result("needs_clarification",located=sorted({e["id"] for g in groups for e in g}),trace=trace,reason="pair identity not fully established")
            g=groups[0];facts={e["id"]:self.project(e,r) for e in g}
            if any(len(x)!=len(r["projection"]) for x in facts.values()):return result("missing_fact",located=[e["id"] for e in g],facts=facts,trace=trace)
            return result("supported_proposal",[e["id"] for e in g],facts=facts,trace=trace)
        if op=="NONE":
            rows,full=candidates("target",atoms,r["answer_unit"] in {"event_set","place_set"} or r["intent"]=="list" or quant=="all")
            rr=eval_rows(rows,atoms,"target")
            # Top-K supported singleton is a proposal, not a unique global identity; set must be exhaustive.
            s=self.select(rr,r,full if r["answer_unit"] in {"event_set","place_set"} or quant=="all" or r["intent"]=="list" else True)
            return {**s,"trace":[t for _,t in rr],"coverage":{"reviewed":len(rows),"exhaustive":full}}
        reverse=c["reverse"];aa=[{**a,"role":"anchor" if a["role"]=="target" else "target" if a["role"]=="related" else a["role"]} for a in atoms] if reverse else atoms
        if r.get("anchor_ref"):
            m=re.fullmatch(r"request_(\d+)_target",r["anchor_ref"])
            if not m or not 1<=int(m[1])<=len(previous):return result("unsupported",reason="invalid reference")
            prev=previous[int(m[1])-1]
            if prev["status"]!="supported_proposal" or len(prev["ids"])!=1:return result("needs_clarification",reason="dependent target unresolved")
            anchor_rows=[self.engine.events[prev["ids"][0]]];full=True
            if any(a["role"]=="anchor" for a in aa):ar=eval_rows(anchor_rows,aa,"anchor")
            else:ar=[(e,{"event":e["id"],"state":SUP,"partial":False,"items":[],"reference":r["anchor_ref"]}) for e in anchor_rows]
        else:
            anchor_rows,full=candidates("anchor",aa,reverse);ar=eval_rows(anchor_rows,aa,"anchor")
        anchors=[e for e,t in ar if t["state"]==SUP];trace={"anchors":[t for _,t in ar],"branches":[],"anchor_exhaustive":full}
        if not anchors or any(t["partial"] for _,t in ar):return result("needs_clarification" if anchors or any(t["partial"] for _,t in ar) else "insufficient_evidence",trace=trace,reason="anchor not resolved")
        outputs=[]
        if reverse and r.get("visit_count") and (len(anchors)!=r["visit_count"] or not full or any(t["state"]==UNK for _,t in ar)):
            return result("needs_clarification",trace=trace,reason="visit count not established")
        for a in anchors:
            seq=self.engine.by_trip[a["trip_id"]];rev=op in {"BEFORE","PREVIOUS"}
            rows=[e for e in (list(reversed(seq)) if rev else seq) if (e["position"]<a["position"] if rev else e["position"]>a["position"])]
            if op in {"NEXT","PREVIOUS"}:rows=rows[:1]
            if c["scope"]=="same_day":rows=[e for e in rows if e["date"]==a["date"]]
            trunc=len(rows)>HOPS;rows=rows[:HOPS];rr=[];bad=False
            for e in rows:
                path=self.engine.path(a,e)
                if not path:bad=True;continue
                t=self.evaluate(e,aa,"target");t["path"]=path;rr.append((e,t))
            trace["branches"].append({"anchor":a["id"],"rows":[t for _,t in rr],"truncated":trunc})
            if bad:outputs.append(result("insufficient_evidence",reason="path missing"));continue
            if reverse:
                if any(t["state"]==SUP for _,t in rr):outputs.append(result("supported_proposal",[a["id"]],facts={a["id"]:self.project(a,r)}))
                elif trunc or any(t["state"]==UNK for _,t in rr):outputs.append(result("needs_clarification",reason="related event unresolved"))
                else:outputs.append(result("insufficient_evidence"))
            elif quant=="first":
                first=next(((e,t) for e,t in rr if t["state"]!=CON),None)
                outputs.append(self.select([first],r) if first and first[1]["state"]==SUP else result("needs_clarification",reason="first matching unresolved"))
            else:outputs.append(self.select(rr,r,not trunc))
        if reverse:
            ids=sorted({i for x in outputs if x["status"]=="supported_proposal" for i in x["ids"]})
            if len(ids)!=1 or not full or any(t["state"]==UNK for _,t in ar) or any(x["status"]=="needs_clarification" for x in outputs):return result("needs_clarification",located=ids,trace=trace,reason="reverse visit identity unresolved")
            return {**next(x for x in outputs if x["ids"]==ids),"trace":trace}
        sig=[(x["status"],x["ids"],x.get("facts",{})) for x in outputs]
        if any(s!=sig[0] for s in sig):return result("needs_clarification",trace=trace,reason="anchor alternatives differ")
        return {**outputs[0],"trace":trace}
    def execute(self,owner,plan):
        readings=[]
        for r in plan["requests"]:
            c,reason=compile_r(r)
            if c is None:readings.append(result("unsupported",reason=reason));continue
            x=self.execute_request(owner,c,readings);readings.append({**x,"compile_log":c["log"]})
        if not readings or any(x["status"]!="supported_proposal" for x in readings):
            status="unsupported" if not readings or any(x["status"]=="unsupported" for x in readings) else "needs_clarification" if any(x["status"]=="needs_clarification" for x in readings) else "missing_fact" if any(x["status"]=="missing_fact" for x in readings) else "insufficient_evidence"
            return result(status,readings=readings)
        return result("supported_proposal",sorted({i for x in readings for i in x["ids"]}),readings=readings)
