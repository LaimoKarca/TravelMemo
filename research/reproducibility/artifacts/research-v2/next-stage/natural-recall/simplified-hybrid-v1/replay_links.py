"""Post-hoc fix: explicit cross-part references already cited elsewhere in response."""
from simple import *
def subset_corpus(c,ids):
    es=[e for e in c["events"] if e["id"] in ids];ts={e["trip_id"] for e in es}
    return {**c,"events":es,"trips":[t for t in c["trips"] if t["id"] in ts],"edges":[e for e in c["edges"] if e["from_id"] in ids and e["to_id"] in ids]}
def link_parts(obj,src):
    out=obj.model_copy(deep=True);links=[]
    # Do not repair or invent source IDs. All model-provided source IDs must already resolve.
    by_event=collections.defaultdict(list)
    for p in out.parts:
        for sid in p.target_source_ids+p.context_source_ids:
            refs=src.resolve([sid])
            if refs is None:return out,[]
            by_event[refs[0]["event"]].append(sid)
    for i,p in enumerate(out.parts):
        local=src.resolve(p.target_source_ids+p.context_source_ids)
        if local is None:continue
        have={x["event"] for x in local}
        for c in p.checks:
            if c.event_id not in have:continue
            if c.kind not in {"after","before","next","previous","next_day","same_trip","same_day"} or c.reference_id in have:continue
            ids=list(dict.fromkeys(by_event.get(c.reference_id,[])))
            if not ids:continue
            p.context_source_ids.extend(s for s in ids if s not in p.context_source_ids and s not in p.target_source_ids)
            links.append({"part":i+1,"reference_event":c.reference_id,"already_cited_sources":ids})
            have.add(c.reference_id)
    return out,links
def main():
    prior=load(H/"unscored.json");packets=load(H/"packets.json");c=load(B/"formal-v1/corpus20.json")
    assert c["synthetic"] is True
    owners={p["owner"] for p in packets.values()}
    c=subset_corpus(c,{e["id"] for e in c["events"] if e["owner_id"] in owners})
    engine=Engine(c,lambda *a:[],5,8);out=[]
    for row in prior:
        if row["method"] not in {"SR","SG"} or "model_output" not in row:continue
        p=packets[row["id"]];ids=p["R" if row["method"]=="SR" else "G"]
        src=Sources(sorted([engine.events[i] for i in ids],key=lambda e:(e["trip_id"],e["position"])))
        obj=Response(**row["model_output"]);linked,links=link_parts(obj,src)
        r=checked(linked,p["question"],src,engine,p["owner"])
        out.append({"id":row["id"],"method":row["method"],"old_status":row["status"],"cross_part_links":links,**r})
    write("link-unscored.json",out)
    labels=load(B/"p6-v1/luna/revision/labels20.json")
    for r in out:
        g=set(labels[r["id"]]["answers"]);r["hit"]=r["status"]=="supported_proposal" and bool(g) and set(r["ids"])==g
        r["wrong"]=r["status"]=="supported_proposal" and not r["hit"]
    write("link-results.json",out)
    print([(r["id"],r["method"],r["old_status"],r["status"],r["hit"],len(r["cross_part_links"])) for r in out])
if __name__=="__main__":main()
