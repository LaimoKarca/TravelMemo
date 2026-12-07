"""Evidence reference protocol and bounded typed execution. No gold access."""
from pathlib import Path
import sys,json,copy,re,hashlib
from typing import Literal
H=Path(__file__).resolve().parent; B=H.parent; ROOT=H.parents[4]; PRIOR=B/"llm-centric-pilot-v1"
sys.path.insert(0,str(PRIOR))
from hybrid import Pilot,Strict,compile_r,canonical,ev,SUP,CON,UNK,result,atomkey
from pydantic import BaseModel
HARD={"price","date","relative_date","trip_day","time_of_day","city","trip_description"}
METADATA={"place_name","date","city","visit_identity"}
def normalize(plan):
    p=copy.deepcopy(plan);changes=[]
    for i,r in enumerate(p["requests"],1):
        if r["relation"]["operator"]=="MULTI_VISIT" and r.get("visit_count")==2 and r["quantifier"]=="all" and r["intent"] in {"list","compare"} and r["answer_unit"]=="event_set":
            if r["intent"]=="list":
                changes.append({"request":i,"rule":"list_visits_compiler_alias","old":"list","new":"compare"})
                r["intent"]="compare"
            for c in r["conditions"]:
                if c["field"]=="date" and c["op"]=="next_day" and c.get("binding")=="visit_2":
                    c["field"]="relative_date";changes.append({"request":i,"rule":"relative_date_type","source":c["source"]})
        # Only a time period, not an exact clock time, is a semantic time-of-day label.
        for c in r["conditions"]:
            if c["field"]=="time_of_day" and c["op"]=="eq" and isinstance(c["value"],str) and not re.fullmatch(r"\d{1,2}:\d{2}",c["value"]):
                c["op"]="semantic";changes.append({"request":i,"rule":"time_period_operator","source":c["source"]})
    return p,changes
def needs_model(a):return a.get("field") not in HARD and a.get("op") not in {"not_required","next_day"}
def fingerprint(e):return hashlib.sha256(json.dumps(e,sort_keys=True,ensure_ascii=False).encode()).hexdigest()
class Sources:
    def __init__(self,events):
        self.events={e["id"]:e for e in events};self.refs={};self.public=[]
        assert len({e["owner_id"] for e in events})==1
        for e in events:
            eid=e["id"];h=fingerprint(e);row={"event_id":eid,"trip_id":e["trip_id"],"position":e["position"],"date":e["date"],"time":e["time"],"sources":[]}
            def add(sid,field,value,start,end):
                x={"id":sid,"event":eid,"field":field,"quote":value,"start":start,"end":end,"version":e["version"],"sha":h}
                assert sid not in self.refs;self.refs[sid]=x;row["sources"].append({"id":sid,"field":field,"text":value})
            for field in ("place_name","date","time","city","category"):
                v=str(e[field]);add(eid+"."+field,field,v,0,len(v))
            for j,m in enumerate(re.finditer(r"[^。；！？\n]+[。；！？\n]?",e["notes"]),1):
                if m[0].strip():add(eid+".n"+str(j),"notes",m[0],m.start(),m.end())
            self.public.append(row)
    def resolve(self,ids):
        if not ids or len(ids)!=len(set(ids)):return None
        out=[]
        for id in ids:
            x=self.refs.get(id)
            if x is None:return None
            e=self.events[x["event"]]
            if e["version"]!=x["version"] or fingerprint(e)!=x["sha"] or str(e[x["field"]])[x["start"]:x["end"]]!=x["quote"]:return None
            out.append(x)
        return out
class Match(Strict):
    event_id:str
    state:Literal["supported","contradicted","unknown"]
    source_ids:list[str]
    reason:str
class AtomGroup(Strict):
    atom_id:str
    matches:list[Match]
    not_recorded_event_ids:list[str]
class Projection(Strict):
    request_id:str
    event_id:str
    field:str
    source_ids:list[str]
class CoverageIssue(Strict):
    span:str
    reason:str
class Grounding(Strict):
    groups:list[AtomGroup]
    projections:list[Projection]
    coverage_issues:list[CoverageIssue]
class Part(Strict):
    answer:str
    target_source_ids:list[str]
    context_source_ids:list[str]
class DirectV2(Strict):
    status:Literal["supported_proposal","needs_clarification","insufficient_evidence","missing_fact"]
    parts:list[Part]
    clarification:str
def prepare_plans(plans):
    reqs={}; atoms={};reverse={};normalized=[]
    for i,p in enumerate(plans,1):
        p,changes=normalize(p);normalized.append({"plan":p,"changes":changes})
        for j,r in enumerate(p["requests"],1):
            rid=f"i{i}r{j}";c,reason=compile_r(r)
            reqs[rid]={"request":r,"compiled":c,"reason":reason}
            if not c:continue
            for a in c["atoms"]:
                if not needs_model(a):continue
                k=(rid,atomkey(a))
                if k in reverse:continue
                aid="p"+str(len(atoms)+1);reverse[k]=aid
                # Never expose competing internal a1/a2 identifiers.
                atom={k:v for k,v in a.items() if k not in {"atom","source_occurrences","also_cue"}}
                atoms[aid]={"request_id":rid,"atom":atom,"key":k}
    return normalized,reqs,atoms,reverse
def packet(question,reqs,atoms,sources):
    return {"question":question,"requests":[{"request_id":k,"plan":{a:b for a,b in x["request"].items() if a!="span_evidence"}} for k,x in reqs.items()],"atoms":[{"atom_id":k,"request_id":x["request_id"],**x["atom"]} for k,x in atoms.items()],"events":sources.public}
def valid_context(ref,event,engine):
    e=engine.events[ref["event"]]
    if e["owner_id"]!=event["owner_id"] or e["trip_id"]!=event["trip_id"] or e["date"]!=event["date"]:return False
    if e["id"]==event["id"]:return True
    if abs(e["position"]-event["position"])>2:return False
    return bool(engine.path(e,event))
def accept(obj,question,reqs,atoms,sources,engine):
    evidence={};projections={};reject=[];bad=set();bad_proj=set();seen_groups=set()
    def no(reason,**kw):reject.append({"reason":reason,**kw})
    for g in obj.groups:
        a=atoms.get(g.atom_id)
        if a is None or g.atom_id in seen_groups:
            no("unknown_or_duplicate_atom",atom=g.atom_id)
            if a is not None:
                for k in list(evidence):
                    if k[0]==g.atom_id:bad.add(k)
            continue
        seen_groups.add(g.atom_id)
        r=reqs[a["request_id"]]["request"];sem=a["atom"]
        for m in g.matches:
            k=(g.atom_id,m.event_id);event=sources.events.get(m.event_id)
            if k in evidence or k in bad:
                bad.add(k);no("duplicate_event_judgment",key=k);continue
            if event is None:no("unknown_event",key=k);continue
            refs=sources.resolve(m.source_ids) if m.source_ids else None
            if m.state!="unknown" and (not refs or any(x["event"]!=m.event_id and not (sem["role"]=="scope" and sem.get("field")=="activity" and valid_context(x,event,engine)) for x in refs)):
                bad.add(k);no("invalid_source_or_scope",key=k,refs=m.source_ids);continue
            evidence[k]={"state":m.state,"reason":m.reason,"refs":refs or [],"version":event["version"],"hash":fingerprint(event)}
        for eid in g.not_recorded_event_ids:
            k=(g.atom_id,eid);event=sources.events.get(eid)
            # Only complete-record selection tests. Absence of mention is never world-level contradiction.
            allowed=sem["role"]=="target" and (r["quantifier"]=="all" or r["relation"]["operator"]=="MULTI_VISIT")
            if not event or not allowed or k in evidence or k in bad:
                if k in evidence:bad.add(k)
                no("invalid_or_conflicting_not_recorded",key=k);continue
            refs=[x for x in sources.refs.values() if x["event"]==eid and x["field"]=="notes"]
            if not refs:no("no_record_to_review",key=k);continue
            evidence[k]={"state":"not_recorded","reason":"Luna explicitly reports no matching recorded activity in reviewed event; not a world claim","refs":refs,"version":event["version"],"hash":fingerprint(event)}
    for k in bad:evidence.pop(k,None)
    for p in obj.projections:
        k=(p.request_id,p.event_id,p.field);r=reqs.get(p.request_id);e=sources.events.get(p.event_id)
        refs=sources.resolve(p.source_ids)
        if k in projections or k in bad_proj:
            bad_proj.add(k);no("duplicate_projection",key=k);continue
        if not r or not e or p.field not in r["request"]["projection"] or p.field in METADATA or not refs or any(x["event"]!=p.event_id or x["field"]!="notes" for x in refs):
            no("invalid_projection",key=k);continue
        projections[k]={"value":" ".join(x["quote"] for x in refs),"field":"notes","quote":" ".join(x["quote"] for x in refs),"sources":refs,"version":e["version"],"hash":fingerprint(e)}
    for k in bad_proj:projections.pop(k,None)
    issues=[]
    for x in obj.coverage_issues:
        if x.span and x.span in question:issues.append(x.model_dump())
        else:no("invalid_coverage_span",span=x.span);issues.append({"span":"","reason":"unverifiable coverage issue"})
    return evidence,projections,issues,reject
class HybridV2(Pilot):
    def __init__(self,corpus,rank,reqs,atoms,reverse,evidence,projections):
        super().__init__(corpus,rank);self.reqs=reqs;self.atoms=atoms;self.reverse=reverse;self.evidence=evidence;self.projections=projections;self.current=None
    def proof(self,a,e,packet):
        if a["atom"] in packet["hard"] or not needs_model(a):return super().proof(a,e,packet)
        aid=self.reverse.get((self.current,atomkey(a)))
        x=self.evidence.get((aid,e["id"]))
        if not x or x["version"]!=e["version"] or x["hash"]!=fingerprint(e):return ev.proof(UNK,reason="no validated source selection")
        # Model not_recorded is a finite-record selection exclusion, not a contradicted fact.
        state={"supported":SUP,"contradicted":CON,"unknown":UNK,"not_recorded":CON}[x["state"]]
        return {"state":state,"record_state":x["state"],"provider":"luna_v2","reason":x["reason"],"sources":x["refs"]}
    def project(self,e,r):
        out={}
        for f in r["projection"]:
            if f in METADATA:
                key="id" if f=="visit_identity" else f
                if e.get(key):out[f]={"value":e[key],"field":key,"quote":e[key]}
            else:
                x=self.projections.get((self.current,e["id"],f))
                if x and x["hash"]==fingerprint(e) and x["version"]==e["version"]:out[f]=x
        return out
    def run(self,owner,normalized,issues):
        readings=[]
        for i,p in enumerate(normalized,1):
            rr=[]
            for j,r in enumerate(p["plan"]["requests"],1):
                self.current=f"i{i}r{j}";c=self.reqs[self.current]["compiled"]
                if not c:rr.append(result("unsupported",reason=self.reqs[self.current]["reason"]));continue
                x=self.execute_request(owner,c,rr);rr.append({**x,"request_id":self.current,"compile_log":c["log"]})
            ok=bool(rr) and all(x["status"]=="supported_proposal" for x in rr)
            status="supported_proposal" if ok else "unsupported" if any(x["status"]=="unsupported" for x in rr) else "needs_clarification" if any(x["status"]=="needs_clarification" for x in rr) else "missing_fact" if any(x["status"]=="missing_fact" for x in rr) else "insufficient_evidence"
            readings.append(result(status,sorted({id for x in rr for id in x["ids"]}) if ok else [],readings=rr))
        sig=[(x["status"],sorted(x["ids"]),[z.get("facts") for z in x["readings"]]) for x in readings]
        if issues:return result("needs_clarification",reason="model reported query coverage gap",coverage_issues=issues,readings=readings)
        if not readings or not all(x==sig[0] for x in sig):return result("needs_clarification",reason="interpretations disagree",readings=readings)
        return result(readings[0]["status"],readings[0]["ids"],readings=readings)
def direct_checked(obj,sources):
    ids=set();parts=[]
    if obj.status!="supported_proposal":
        if obj.parts:return result("invalid_evidence",reason="non-answer with parts")
        return result(obj.status,clarification=obj.clarification)
    if not obj.parts:return result("invalid_evidence",reason="missing parts")
    for p in obj.parts:
        refs=sources.resolve(p.target_source_ids)
        ctx=sources.resolve(p.context_source_ids) if p.context_source_ids else []
        if not p.answer.strip() or not refs or ctx is None:return result("invalid_evidence",reason="invalid source reference")
        ids.update(x["event"] for x in refs)
        parts.append({"answer":p.answer,"target_sources":refs,"context_sources":ctx})
    return result("supported_proposal",sorted(ids),parts=parts)
