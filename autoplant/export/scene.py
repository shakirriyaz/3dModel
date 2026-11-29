"""Self-contained HTML 3D viewer (no external dependencies) + scene JSON."""
from __future__ import annotations
import json
from ..model import Project, Route
from .. import supports as supmod
from ..standards import get_profile
from .. import rack as rackmod


def scene_dict(prj: Project, routes: dict[str, Route], stamp: str, qc=None, bom=None) -> dict:
    eq = []
    for e in prj.equipment:
        lo, hi = e.box()
        eq.append({"id": e.id, "kind": e.kind, "shape": e.shape, "lo": lo, "hi": hi, "area": e.area or "-",
                   "size": e.size, "elevation": e.elevation, "position": e.position,
                   "nozzles": [{"id": n.id, "p": e.nozzle_pos(n), "d": n.direction, "nps": n.nps} for n in e.nozzles]})
    lines = []
    for ln in prj.lines:
        rt = routes.get(ln.id)
        if rt and rt.status == "routed":
            dm = prj.dims(ln)
            try:
                sp_info = supmod.allowable_span(prj, ln, get_profile(prj.standard))
            except Exception:
                sp_info = {"span": 0, "basis": ""}
            lines.append({"id": ln.id, "allow_span": round(sp_info["span"]), "span_basis": sp_info["basis"], "supports_manual": ln.supports_manual, "nps": ln.nps, "r": dm.r, "od": dm.od, "takeoff": dm.takeoff, "points": rt.points,
                          "from": ln.from_, "to": ln.to, "spec": ln.spec, "service": ln.service,
                          "route": rt.note or "open routing", "loops": rt.loops, "vents_drains": rt.vents_drains, "valve_stems": rt.valve_stems, "expansion_joints": ln.expansion_joints, "insulation": ln.insulation_mm, "slope": ln.slope_pct,
                          "valves": [[v, p] for v, p in rt.valve_positions]})
    from .. import structure as _structure
    steel = [{"id": n, "lo": lo, "hi": hi} for n, lo, hi in list(rackmod.boxes(prj)) + _structure.members(prj)]
    sup = [{"id": s.id, "line": s.line, "kind": s.kind, "mounting": s.mounting, "p": s.pos, "h": s.height, "s": s.s,
            "load_op": s.load_op_n, "load_hydro": s.load_hydro_n, "lateral": s.lateral_n, "code": s.code, "desc": s.description,
            "auto": s.auto, "note": s.note, "hot": s.hot_load_n, "cold": s.cold_load_n, "rate": s.spring_rate_n_mm, "travel": s.travel_mm,
            "axis": s.axis, "capacity": s.capacity_n, "section": s.steel_section, "util": s.steel_util} for s in prj.supports]
    st = prj._stress[0] if prj._stress is not None else None
    for l_ in lines:
        ls = st.lines.get(l_["id"]) if st else None
        if ls is not None and not ls.note:
            l_["stress"] = {"r_sus": round(float(ls.r_sus), 3), "r_exp": round(float(ls.r_exp), 3), "r_occ": round(float(ls.r_occ), 3), "r_hydro": round(float(ls.r_hydro), 3), "sag": round(float(ls.sag_mm), 2), "ok": bool(ls.ok), "temp": ls.temp_c,
                            "nodes": [{"p": list(n.p), "r": round(float(max(n.r_sus, n.r_exp)), 3), "d": list(n.disp)} for n in ls.nodes]}
        ln_ = next((x for x in prj.lines if x.id == l_["id"]), None)
        if ln_ is not None:
            from ..design import check as dchk
            from ..standards import get_profile as _gp
            dd = dchk.line_data(prj, routes, _gp(prj.standard), ln_)
            l_["design"] = {k: (round(float(dd[k]), 3) if isinstance(dd.get(k), float) else dd.get(k)) for k in
                            ("t_required_nominal", "margin_pct", "mawp_bar", "rating_class", "rating_bar", "velocity_ms", "erosional_ms", "dp_bar_per_100m", "dp_bar") if k in dd}
            l_["flow"] = ln_.flow_m3h
        l_["design_temp"] = next((x.design_temp_c for x in prj.lines if x.id == l_["id"]), None)
        l_["design_pressure"] = next((x.design_pressure_bar for x in prj.lines if x.id == l_["id"]), None)
    if st:
        for s_ in sup:
            v = st.supports.get(s_["id"])
            if v:
                s_["stress"] = {"fz_sus": round(v["fz_sus"]), "fz_ope": round(v["fz_ope"]), "lat_ope": round(v["lateral_ope"]), "lift": bool(v["lift_off"]), "occ": round(v.get("occ_load_n", 0.0)), "travel_axis": round(v.get("travel_axis_mm", 0.0), 1)}
    d = {"name": prj.name, "stamp": stamp, "equipment": eq, "lines": lines, "steel": steel, "supports": sup,
         "rack": {"bay": prj.rack.bay, "active": prj.rack.active},
         "stress_log": (prj._stress[1] if prj._stress is not None else []), "stress_nozzles": (st.nozzles if st else []),
         "platforms": prj.platforms, "steel_schedule": getattr(prj, "_steel", None) or [], "stress_on": bool(st and st.lines), "autofix": prj.stress_autofix, "autoloops": prj.stress_autoloops, "springs_auto": prj.springs_auto, "snubbers_auto": prj.snubbers_auto, "seismic_g": prj.seismic_g, "psv_thrust": prj.psv_thrust, "wind_speed": prj.wind_speed_ms, "stress_code": prj.stress_code, "joints": (st.joints if st else []), "response_spectrum": prj.response_spectrum, "rs_damping": prj.rs_damping, "rs_spectrum": prj.rs_spectrum, "modal": (st.modal if st else []), "transient_events": prj.transients, "transients": (st.transients if st else []), "hydrotest": prj.hydrotest, "stress_external": (prj.stress_external or {}).get("source"),
         "failed": [{"id": k, "note": v.note} for k, v in routes.items() if v.status != "routed"]}
    if qc is not None:
        d["qc"] = json.loads(qc.model_dump_json())
    if bom is not None:
        d["bom"] = bom
    return d


def write_scene_json(prj, routes, path, stamp, qc=None, bom=None):
    with open(path, "w") as f:
        json.dump(scene_dict(prj, routes, stamp, qc, bom), f)


def write_viewer(prj, routes, path, stamp):
    data = json.dumps(scene_dict(prj, routes, stamp))
    with open(path, "w") as f:
        f.write(VIEWER.replace("__DATA__", data))


VIEWER = r"""<!doctype html><html><head><meta charset="utf-8"><title>Plant 3D viewer</title>
<style>html,body{margin:0;height:100%;background:#10151c;color:#dde;font:13px Arial}
canvas{display:block;width:100%;height:100%}#hud{position:fixed;left:10px;top:8px;pointer-events:none}
#leg{position:fixed;right:10px;top:8px;background:#0008;padding:6px 10px;border-radius:6px;max-height:80vh;overflow:auto}
.ok{color:#6d6}.bad{color:#f66}</style></head><body><canvas id="c"></canvas>
<div id="hud"></div><div id="leg"></div>
<script>
const D=__DATA__;
const cv=document.getElementById('c'),ctx=cv.getContext('2d');
let az=-0.9,el=0.55,zoom=1,pan=[0,0],drag=null;
const all=[...D.equipment.flatMap(e=>[e.lo,e.hi]),...D.lines.flatMap(l=>l.points),...(D.steel||[]).flatMap(e=>[e.lo,e.hi])];
const mn=[0,1,2].map(i=>Math.min(...all.map(p=>p[i]))),mx=[0,1,2].map(i=>Math.max(...all.map(p=>p[i])));
const ctr=mn.map((v,i)=>(v+mx[i])/2),span=Math.max(...mx.map((v,i)=>v-mn[i]));
const colors=['#4fc3f7','#ffb74d','#81c784','#ba68c8','#f06292','#fff176','#4db6ac','#a1887f'];
document.getElementById('hud').innerHTML='<b>'+D.name+'</b><br><span class="'+(D.stamp.includes('PASSED')?'ok':'bad')+'">'+D.stamp+'</span><br>drag: orbit · shift+drag: pan · wheel: zoom';
document.getElementById('leg').innerHTML=D.lines.map((l,i)=>'<div><span style="color:'+colors[i%8]+'">&#9632;</span> '+l.id+' ('+l.nps+'")</div>').join('');
function rot(p){let x=p[0]-ctr[0],y=p[1]-ctr[1],z=p[2]-ctr[2];
 let x1=x*Math.cos(az)-y*Math.sin(az),y1=x*Math.sin(az)+y*Math.cos(az);
 let y2=y1*Math.cos(el)-z*Math.sin(el),z2=y1*Math.sin(el)+z*Math.cos(el);return [x1,y2,z2];}
function pr(p){const q=rot(p),s=Math.min(cv.width,cv.height)/span*0.8*zoom;return [cv.width/2+pan[0]+q[0]*s,cv.height/2+pan[1]-q[2]*s,q[1],s];}
function line(a,b,col,w){const A=pr(a),B=pr(b);ctx.strokeStyle=col;ctx.lineWidth=w;ctx.beginPath();ctx.moveTo(A[0],A[1]);ctx.lineTo(B[0],B[1]);ctx.stroke();}
function box(lo,hi,col){const c=[];for(let i=0;i<8;i++)c.push([i&1?hi[0]:lo[0],i&2?hi[1]:lo[1],i&4?hi[2]:lo[2]]);
 [[0,1],[2,3],[4,5],[6,7],[0,2],[1,3],[4,6],[5,7],[0,4],[1,5],[2,6],[3,7]].forEach(e=>line(c[e[0]],c[e[1]],col,1));}
function cyl(e){const r=(e.hi[0]-e.lo[0])/2,cx=(e.lo[0]+e.hi[0])/2,cy=(e.lo[1]+e.hi[1])/2;
 for(const z of [e.lo[2],e.hi[2]]){let prev=null;for(let k=0;k<=24;k++){const a=k/24*Math.PI*2,p=[cx+r*Math.cos(a),cy+r*Math.sin(a),z];if(prev)line(prev,p,'#9ab',1);prev=p;}}
 for(let k=0;k<8;k++){const a=k/8*Math.PI*2;line([cx+r*Math.cos(a),cy+r*Math.sin(a),e.lo[2]],[cx+r*Math.cos(a),cy+r*Math.sin(a),e.hi[2]],'#9ab',1);}}
function cylh(e){const r=(e.hi[1]-e.lo[1])/2,cy=(e.lo[1]+e.hi[1])/2,cz=(e.lo[2]+e.hi[2])/2;
 for(const x of [e.lo[0],e.hi[0]]){let prev=null;for(let k=0;k<=24;k++){const a=k/24*Math.PI*2,p=[x,cy+r*Math.cos(a),cz+r*Math.sin(a)];if(prev)line(prev,p,'#9ab',1);prev=p;}}
 for(let k=0;k<8;k++){const a=k/8*Math.PI*2;line([e.lo[0],cy+r*Math.cos(a),cz+r*Math.sin(a)],[e.hi[0],cy+r*Math.cos(a),cz+r*Math.sin(a)],'#9ab',1);}}
function marker3(p,col){const q=pr(p);ctx.fillStyle=col;ctx.fillRect(q[0]-4,q[1]-4,8,8);ctx.strokeStyle='#000';ctx.lineWidth=1;ctx.strokeRect(q[0]-4,q[1]-4,8,8);}
function draw(){cv.width=innerWidth;cv.height=innerHeight;ctx.clearRect(0,0,cv.width,cv.height);
 // grid
 const g=Math.ceil(span/10/1000)*1000;for(let x=Math.floor(mn[0]/g)*g;x<=mx[0]+g;x+=g)line([x,mn[1]-g,0],[x,mx[1]+g,0],'#233',1);
 for(let y=Math.floor(mn[1]/g)*g;y<=mx[1]+g;y+=g)line([mn[0]-g,y,0],[mx[0]+g,y,0],'#233',1);
 D.equipment.forEach(e=>{if(e.shape==='cylinder_v')cyl(e);else if(e.shape==='cylinder_h')cylh(e);else box(e.lo,e.hi,'#9ab');
  const c=pr([(e.lo[0]+e.hi[0])/2,(e.lo[1]+e.hi[1])/2,e.hi[2]]);ctx.fillStyle='#cde';ctx.fillText(e.id,c[0]-12,c[1]-6);
  e.nozzles.forEach(n=>{const p=pr(n.p);ctx.fillStyle='#fff';ctx.fillRect(p[0]-2,p[1]-2,4,4);});});
 (D.steel||[]).forEach(e=>box(e.lo,e.hi,'#6b7a8f'));
 (D.supports||[]).forEach(s=>{const c={rest:'#7ddc7d',guide:'#ffd54f',anchor:'#ff6b6b',riser_guide:'#4dd0e1',hanger:'#ce93d8',spring:'#66bb6a',constant:'#26a69a',snubber:'#ec407a'}[s.kind]||'#7ddc7d';if(s.h>0&&(s.mounting==='stanchion'||s.mounting==='rack_beam'))line([s.p[0],s.p[1],s.p[2]-s.h],s.p,'#889',1);marker3(s.p,c);});
 const segs=[];D.lines.forEach((l,i)=>{for(let k=0;k<l.points.length-1;k++){const a=l.points[k],b=l.points[k+1];segs.push({a,b,l,i,d:(pr(a)[2]+pr(b)[2])/2});}});
 segs.sort((p,q)=>q.d-p.d);
 segs.forEach(s=>{const sc=pr(s.a)[3];line(s.a,s.b,colors[s.i%8],Math.max(2,s.l.r*2*sc));});
 D.lines.forEach((l,i)=>{l.points.slice(1,-1).forEach(p=>{const q=pr(p);ctx.fillStyle=colors[i%8];ctx.beginPath();ctx.arc(q[0],q[1],Math.max(2,l.r*1.1*q[3]),0,7);ctx.fill();});
  l.valves.forEach(v=>{const q=pr(v[1]);ctx.fillStyle='#fc0';ctx.fillRect(q[0]-5,q[1]-5,10,10);});});}
cv.onmousedown=e=>drag={x:e.clientX,y:e.clientY,s:e.shiftKey};onmouseup=()=>drag=null;
onmousemove=e=>{if(!drag)return;const dx=e.clientX-drag.x,dy=e.clientY-drag.y;drag.x=e.clientX;drag.y=e.clientY;
 if(drag.s){pan[0]+=dx;pan[1]+=dy;}else{az+=dx*0.008;el=Math.max(-1.5,Math.min(1.5,el+dy*0.008));}draw();};
cv.onwheel=e=>{e.preventDefault();zoom*=e.deltaY<0?1.1:0.9;draw();};onresize=draw;draw();
</script></body></html>"""
