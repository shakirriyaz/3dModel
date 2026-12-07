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
    from .. import steel_detail as _sdet
    sdl = getattr(prj, "steel_detail", None) or {}
    detail = {"members": [{"id": m["id"], "lo": m["lo"], "hi": m["hi"], "kind": m["kind"], "section": m["section"]} for m in sdl.get("members", [])],
              "plates": sdl.get("plates", []), "braces": [{k: b[k] for k in ("id", "a", "b", "w", "section", "kind")} for b in sdl.get("braces", [])],
              "bolts": [[b["p"][0], b["p"][1], b["p"][2], b["axis"], b["d"], b["len"]] for b in sdl.get("bolts", [])]}
    sup = [{"id": s.id, "line": s.line, "kind": s.kind, "mounting": s.mounting, "p": s.pos, "h": s.height, "s": s.s,
            "load_op": s.load_op_n, "load_hydro": s.load_hydro_n, "lateral": s.lateral_n, "code": s.code, "desc": s.description,
            "auto": s.auto, "base_z": _base_z(prj, s), "note": s.note, "hot": s.hot_load_n, "cold": s.cold_load_n, "rate": s.spring_rate_n_mm, "travel": s.travel_mm,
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
         "platforms": list(prj.platforms) + list(prj.level_decks), "svc_layers": _svc_layers(prj), "detail": detail, "chainwheels": prj.chainwheels, "connections": sdl.get("connections", []), "steel_schedule": getattr(prj, "_steel", None) or [], "stress_on": bool(st and st.lines), "autofix": prj.stress_autofix, "autoloops": prj.stress_autoloops, "springs_auto": prj.springs_auto, "snubbers_auto": prj.snubbers_auto, "seismic_g": prj.seismic_g, "psv_thrust": prj.psv_thrust, "wind_speed": prj.wind_speed_ms, "stress_code": prj.stress_code, "joints": (st.joints if st else []), "response_spectrum": prj.response_spectrum, "rs_damping": prj.rs_damping, "rs_spectrum": prj.rs_spectrum, "modal": (st.modal if st else []), "transient_events": prj.transients, "transients": (st.transients if st else []), "hydrotest": prj.hydrotest, "stress_external": (prj.stress_external or {}).get("source"),
         "failed": [{"id": k, "note": v.note} for k, v in routes.items() if v.status != "routed"]}
    if qc is not None:
        d["qc"] = json.loads(qc.model_dump_json())
    if bom is not None:
        d["bom"] = bom
    return d


def _svc_layers(prj):
    try:
        from ..services import viewer as _sv
        return _sv.layers(prj)
    except Exception:
        return {}


def write_scene_json(prj, routes, path, stamp, qc=None, bom=None):
    with open(path, "w") as f:
        json.dump(scene_dict(prj, routes, stamp, qc, bom), f)


def _base_z(prj, s):
    """Elevation of whatever carries the shoe (grade, rack beam top, steel top); None when it hangs from a bracket."""
    from .. import rack as rackmod
    if s.mounting in ("stanchion", "sleeper"):
        return 0.0
    if s.mounting == "rack_beam":
        return s.pos[2] - rackmod.BEAM_TOP_BELOW
    if s.mounting == "needs_steel" and s.steel_member:
        fr = next((f for f in prj.support_steel if f["id"] == s.steel_member), None)
        if fr is not None and fr["kind"] != "bracket":
            ln = next((l for l in prj.lines if l.id == s.line), None)
            return s.pos[2] - (prj.dims(ln).rc if ln else 60.0) - 100.0
    return None


def write_viewer(prj, routes, path, stamp):
    data = json.dumps(scene_dict(prj, routes, stamp))
    with open(path, "w") as f:
        f.write(VIEWER.replace("__DATA__", data))


VIEWER = r"""<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Plant 3D viewer</title>
<style>html,body{margin:0;height:100%;background:#10151c;color:#dde;font:13px Arial;overflow:hidden}
canvas{display:block;width:100%;height:100%}#hud{position:fixed;left:10px;top:8px;pointer-events:none;text-shadow:0 0 4px #000}
#leg{position:fixed;right:10px;top:8px;background:#0009;padding:6px 10px;border-radius:6px;max-height:80vh;overflow:auto}
#tags{position:fixed;left:0;top:0;pointer-events:none}.tg{position:absolute;color:#e8f0ff;font-size:12px;text-shadow:0 0 3px #000,0 0 3px #000;transform:translate(-50%,-100%);white-space:nowrap}
.ok{color:#6d6}.bad{color:#f66}label{display:block;cursor:pointer}#err{position:fixed;left:50%;top:40%;transform:translateX(-50%);display:none}</style></head><body><canvas id="c"></canvas>
<div id="tags"></div><div id="hud"></div><div id="leg"></div><div id="err">WebGL is not available in this browser.</div>
<script>
const D=__DATA__;
const cv=document.getElementById('c'),gl=cv.getContext('webgl',{antialias:true});
if(!gl){document.getElementById('err').style.display='block';}
const colors=['#4fc3f7','#ffb74d','#81c784','#ba68c8','#f06292','#fff176','#4db6ac','#a1887f'];
const hex=h=>[1,3,5].map(i=>parseInt(h.substr(i,2),16)/255);
const V3={sub:(a,b)=>[a[0]-b[0],a[1]-b[1],a[2]-b[2]],add:(a,b)=>[a[0]+b[0],a[1]+b[1],a[2]+b[2]],mul:(a,k)=>[a[0]*k,a[1]*k,a[2]*k],
 dot:(a,b)=>a[0]*b[0]+a[1]*b[1]+a[2]*b[2],cross:(a,b)=>[a[1]*b[2]-a[2]*b[1],a[2]*b[0]-a[0]*b[2],a[0]*b[1]-a[1]*b[0]],
 len:a=>Math.hypot(a[0],a[1],a[2]),norm:a=>{const l=Math.hypot(a[0],a[1],a[2])||1;return [a[0]/l,a[1]/l,a[2]/l];}};
function Mesh(){this.p=[];this.n=[];this.c=[];}
Mesh.prototype.tri=function(a,b,c,col,n){if(!n)n=V3.norm(V3.cross(V3.sub(b,a),V3.sub(c,a)));for(const v of [a,b,c]){this.p.push(v[0],v[1],v[2]);this.n.push(n[0],n[1],n[2]);this.c.push(col[0],col[1],col[2]);}};
Mesh.prototype.quad=function(a,b,c,d,col,n){this.tri(a,b,c,col,n);this.tri(a,c,d,col,n);};
function basis(ax){const a=V3.norm(ax),r=Math.abs(a[2])<0.9?[0,0,1]:[1,0,0];const u=V3.norm(V3.cross(a,r)),w=V3.cross(a,u);return [a,u,w];}
// frustum / cylinder from p0 to p1, radii r0,r1, optional flat caps
Mesh.prototype.cyl=function(p0,p1,r0,r1,col,n,caps){n=n||20;const [a,u,w]=basis(V3.sub(p1,p0));const ring=(p,r,k)=>{const t=k/n*Math.PI*2;return V3.add(p,V3.add(V3.mul(u,r*Math.cos(t)),V3.mul(w,r*Math.sin(t))));};
 const sl=(r0-r1)/(V3.len(V3.sub(p1,p0))||1);
 for(let k=0;k<n;k++){const t0=k/n*Math.PI*2,t1=(k+1)/n*Math.PI*2;
  const n0=V3.norm(V3.add(V3.add(V3.mul(u,Math.cos(t0)),V3.mul(w,Math.sin(t0))),V3.mul(a,sl))),n1=V3.norm(V3.add(V3.add(V3.mul(u,Math.cos(t1)),V3.mul(w,Math.sin(t1))),V3.mul(a,sl)));
  const A=ring(p0,r0,k),B=ring(p0,r0,k+1),C=ring(p1,r1,k+1),Dd=ring(p1,r1,k);
  for(const [v,nn] of [[A,n0],[B,n1],[C,n1],[A,n0],[C,n1],[Dd,n0]]){this.p.push(v[0],v[1],v[2]);this.n.push(nn[0],nn[1],nn[2]);this.c.push(col[0],col[1],col[2]);}
  if(caps){if(r0>0)this.tri(p0,B,A,col,V3.mul(a,-1));if(r1>0)this.tri(p1,Dd,C,col,a);}}};
// tube along a planar path P (array of points), plane normal ax: smooth rings, no gaps at bends
Mesh.prototype.sweep=function(P,r,col,n,ax){const R=[];for(let i=0;i<P.length;i++){const t=V3.norm(i===0?V3.sub(P[1],P[0]):i===P.length-1?V3.sub(P[i],P[i-1]):V3.sub(P[i+1],P[i-1]));const w=V3.norm(V3.cross(t,ax));
 const ring=[];for(let k=0;k<=n;k++){const a=k/n*Math.PI*2,d=V3.add(V3.mul(ax,Math.cos(a)),V3.mul(w,Math.sin(a)));ring.push([V3.add(P[i],V3.mul(d,r)),d]);}R.push(ring);}
 for(let i=0;i<R.length-1;i++)for(let k=0;k<n;k++){const A=R[i][k],B=R[i][k+1],C=R[i+1][k+1],E=R[i+1][k];for(const q of [[A,B,C],[A,C,E]])for(const v of q){this.p.push(v[0][0],v[0][1],v[0][2]);this.n.push(v[1][0],v[1][1],v[1][2]);this.c.push(col[0],col[1],col[2]);}}};
Mesh.prototype.box=function(lo,hi,col){const c=i=>[i&1?hi[0]:lo[0],i&2?hi[1]:lo[1],i&4?hi[2]:lo[2]];
 const F=[[[0,2,3,1],[0,0,-1]],[[4,5,7,6],[0,0,1]],[[0,1,5,4],[0,-1,0]],[[2,6,7,3],[0,1,0]],[[0,4,6,2],[-1,0,0]],[[1,3,7,5],[1,0,0]]];
 for(const [f,n] of F)this.quad(c(f[0]),c(f[1]),c(f[2]),c(f[3]),col,n);};
Mesh.prototype.sphere=function(c,r,col,n){n=n||10;const m=Math.max(4,n>>1);for(let i=0;i<m;i++){const a0=i/m*Math.PI-Math.PI/2,a1=(i+1)/m*Math.PI-Math.PI/2;
 for(let k=0;k<n;k++){const t0=k/n*Math.PI*2,t1=(k+1)/n*Math.PI*2;const P=(a,t)=>{const d=[Math.cos(a)*Math.cos(t),Math.cos(a)*Math.sin(t),Math.sin(a)];return [V3.add(c,V3.mul(d,r)),d];};
 const A=P(a0,t0),B=P(a0,t1),C=P(a1,t1),E=P(a1,t0);for(const q of [[A,B,C],[A,C,E]])for(const v of q){this.p.push(...v[0]);this.n.push(...v[1]);this.c.push(...col);}}}};
// ellipsoidal head: base centre c, axis a (pointing outwards), radius r, depth h
Mesh.prototype.head=function(c,ax,r,h,col,n){n=n||20;const [a,u,w]=basis(ax);const m=5;
 const P=(i,k)=>{const al=i/m*Math.PI/2,t=k/n*Math.PI*2;const rr=r*Math.cos(al),hh=h*Math.sin(al);const d=V3.add(V3.mul(u,Math.cos(t)),V3.mul(w,Math.sin(t)));
  const pos=V3.add(V3.add(c,V3.mul(d,rr)),V3.mul(a,hh));const nn=V3.norm(V3.add(V3.mul(d,Math.cos(al)/r),V3.mul(a,Math.sin(al)/(h||1))));return [pos,nn];};
 for(let i=0;i<m;i++)for(let k=0;k<n;k++){const A=P(i,k),B=P(i,k+1),C=P(i+1,k+1),E=P(i+1,k);for(const q of [[A,B,C],[A,C,E]])for(const v of q){this.p.push(...v[0]);this.n.push(...v[1]);this.c.push(...col);}}};
const KC={pump:'#3b82c4',exchanger:'#e08a3c',vessel_vertical:'#8fa3b8',vessel_horizontal:'#8fa3b8',column:'#a9b8c8',generic:'#9aa4ae'};
function equipment(M,e){const col=hex(e.shape==='cylinder_v'||e.shape==='cylinder_h'?(KC[e.kind]||'#8fa3b8'):(KC[e.kind]||KC.generic));const lo=e.lo,hi=e.hi,s=[hi[0]-lo[0],hi[1]-lo[1],hi[2]-lo[2]];
 const cx=(lo[0]+hi[0])/2,cy=(lo[1]+hi[1])/2,cz=(lo[2]+hi[2])/2;
 if(e.shape==='cylinder_v'||(e.kind==='column'||e.kind==='vessel_vertical')&&!e.shape){const r=Math.min(s[0],s[1])/2,h=Math.min(r*0.5,s[2]*0.2);const z0=lo[2]+h,z1=hi[2]-h;
  M.cyl([cx,cy,z0],[cx,cy,z1],r,r,col,28,false);M.head([cx,cy,z1],[0,0,1],r,h,col,28);M.head([cx,cy,z0],[0,0,-1],r,h,col,28);
  M.box([cx-r*0.9,cy-r*0.9,lo[2]-0.0],[cx+r*0.9,cy+r*0.9,lo[2]+Math.min(300,s[2]*0.03)],hex('#555e68'));
  {const mz=lo[2]+Math.min(s[2]*0.3,1800),mr=Math.min(300,r*0.4);M.cyl([cx,cy-r*0.98,mz],[cx,cy-r-350,mz],mr,mr,col,18,true);flange(M,[cx,cy-r-350,mz],[0,-1,0],mr*1.35,40,hex('#b9c0c9'));M.cyl([cx,cy-r-350,mz],[cx,cy-r-390,mz],mr*1.3,mr*1.3,hex('#8d96a3'),18,true);   // manway + blind flange
   for(const a of [0.8,2.4,4.0]){const lx=cx+r*Math.cos(a),ly=cy+r*Math.sin(a);M.box([lx-60,ly-60,hi[2]-h-120],[lx+60,ly+60,hi[2]-h+60],hex('#8d96a3'));}   // lifting lugs
   if(e.kind==='vessel_vertical'||!e.kind){const n=4;for(let k=0;k<n;k++){const a=k/n*Math.PI*2+Math.PI/4,lx=cx+r*0.8*Math.cos(a),ly=cy+r*0.8*Math.sin(a);M.box([lx-90,ly-90,lo[2]],[lx+90,ly+90,lo[2]+Math.min(300,s[2]*0.03)+10],hex('#6b7480'));}}}
  if(e.kind==='column'){for(let k=1;k<4;k++){const z=lo[2]+s[2]*k/4;M.cyl([cx,cy,z-30],[cx,cy,z+30],r*1.03,r*1.03,hex('#7f8c99'),28,false);}}
  return;}
 if(e.shape==='cylinder_h'||e.kind==='vessel_horizontal'||e.kind==='exchanger'){const alongX=s[0]>=s[1];const L=alongX?s[0]:s[1],D=alongX?Math.min(s[1],s[2]):Math.min(s[0],s[2]);const r=Math.min(D/2,s[2]/2);const h=Math.min(r*0.5,L*0.12);
  const ax=alongX?[1,0,0]:[0,1,0];const zc=lo[2]+s[2]-r;const c0=alongX?[lo[0]+h,cy,zc]:[cx,lo[1]+h,zc],c1=alongX?[hi[0]-h,cy,zc]:[cx,hi[1]-h,zc];
  M.cyl(c0,c1,r,r,col,28,false);M.head(c0,V3.mul(ax,-1),r,h,col,28);M.head(c1,ax,r,h,col,28);
  if(e.kind==='exchanger'){const mid=V3.mul(V3.add(c0,c1),0.5);M.cyl(V3.add(c0,V3.mul(ax,(L-2*h)*0.18)),V3.add(c0,V3.mul(ax,(L-2*h)*0.18+60)),r*1.12,r*1.12,hex('#c2692a'),28,true);}
  {const p=V3.add(c0,V3.mul(ax,(L-2*h)*0.5)),mr=Math.min(250,r*0.35);if(e.kind!=='exchanger'){M.cyl([p[0],p[1],zc+r*0.95],[p[0],p[1],zc+r+300],mr,mr,col,16,true);flange(M,[p[0],p[1],zc+r+300],[0,0,1],mr*1.35,36,hex('#b9c0c9'));M.cyl([p[0],p[1],zc+r+300],[p[0],p[1],zc+r+340],mr*1.3,mr*1.3,hex('#8d96a3'),16,true);}
   else{const q=V3.add(c0,V3.mul(ax,(L-2*h)*0.7));M.cyl([q[0],q[1],zc+r*0.95],[q[0],q[1],zc+r+160],70,70,col,10,true);flange(M,[q[0],q[1],zc+r+160],[0,0,1],110,26,hex('#b9c0c9'));
    for(const f of [0.06,0.94]){const w=V3.add(c0,V3.mul(ax,(L-2*h)*f));M.cyl([w[0],w[1],zc-r],[w[0],w[1],zc+r*0.2],0,0,col,4,false);}}}
  for(const f of [0.2,0.8]){const p=V3.add(c0,V3.mul(ax,(L-2*h)*f));M.box(alongX?[p[0]-120,cy-r*0.6,lo[2]]:[cx-r*0.6,p[1]-120,lo[2]],alongX?[p[0]+120,cy+r*0.6,zc-r*0.6]:[cx+r*0.6,p[1]+120,zc-r*0.6],hex('#555e68'));}
  return;}
 if(e.kind==='pump'){const alongX=s[0]>=s[1];const bh=Math.min(200,s[2]*0.15);M.box(lo,[hi[0],hi[1],lo[2]+bh],hex('#4b5560'));
  const r=Math.min(s[2]*0.3,(alongX?s[1]:s[0])*0.3);const zc=lo[2]+bh+r*1.05;const L=alongX?s[0]:s[1];
  const a=alongX?[lo[0]+L*0.05,cy,zc]:[cx,lo[1]+L*0.05,zc],b=alongX?[lo[0]+L*0.35,cy,zc]:[cx,lo[1]+L*0.35,zc],m1=alongX?[lo[0]+L*0.95,cy,zc]:[cx,lo[1]+L*0.95,zc];
  M.cyl(a,b,r*1.25,r*1.25,col,24,true);M.cyl(b,m1,r*0.95,r*0.95,hex('#5a9bd8'),24,true);
  M.cyl([b[0],b[1],zc],[b[0],b[1],zc+r*1.5],r*0.45,r*0.45,hex('#8fb8e0'),16,true);
  const lp=(u,v,t)=>[u[0]+(v[0]-u[0])*t,u[1]+(v[1]-u[1])*t,u[2]+(v[2]-u[2])*t];
  M.cyl(lp(b,m1,0.0),lp(b,m1,0.13),r*1.08,r*1.08,hex('#d4a82a'),20,true);                       // coupling guard
  M.cyl(lp(b,m1,0.84),m1,r*1.0,r*0.8,hex('#4d78a8'),20,true);                                    // fan cowl
  const tb=lp(b,m1,0.55);M.box([tb[0]-r*0.35,tb[1]-r*0.35,zc+r*0.9],[tb[0]+r*0.35,tb[1]+r*0.35,zc+r*1.35],hex('#2f5f8f'));   // terminal box
  for(const f of [0.1,0.9])for(const sg of [-1,1]){const q=alongX?[lo[0]+L*f,cy+sg*(s[1]*0.42),lo[2]+bh]:[cx+sg*(s[0]*0.42),lo[1]+L*f,lo[2]+bh];M.cyl(q,[q[0],q[1],q[2]+bh*0.4],18,18,hex('#9aa4b0'),8,true);}   // hold-down bolts
  return;}
 M.box(lo,hi,col);}

// ---- platform parts: handrails with posts/bars/toe board, stairs with stringers/treads, caged ladders
function handrail(M,lo,hi){const dx=hi[0]-lo[0],dy=hi[1]-lo[1],ax=dx>=dy,L=ax?dx:dy,z0=lo[2],z1=hi[2],H=z1-z0;const cc=ax?(lo[1]+hi[1])/2:(lo[0]+hi[0])/2,c0=ax?lo[0]:lo[1];
 const P=(t,z)=>ax?[c0+t,cc,z]:[cc,c0+t,z];const steel=hex('#c9ced6'),n=Math.max(1,Math.ceil(L/1200));
 for(let k=0;k<=n;k++){const t=L*k/n;M.box(ax?[P(t,z0)[0]-20,cc-20,z0]:[cc-20,P(t,z0)[1]-20,z0],ax?[P(t,z0)[0]+20,cc+20,z1]:[cc+20,P(t,z0)[1]+20,z1],steel);}
 M.cyl(P(0,z1-20),P(L,z1-20),22,22,steel,8,true);M.cyl(P(0,z0+H*0.5),P(L,z0+H*0.5),18,18,steel,8,true);
 M.box(ax?[c0,cc-5,z0]:[cc-5,c0,z0],ax?[c0+L,cc+5,z0+150]:[cc+5,c0+L,z0+150],hex('#8d96a3'));}
function accessDir(pl,a){const side=a.side||'-y';return {'-y':[0,1],'+y':[0,-1],'-x':[1,0],'+x':[-1,0]}[side]||[0,1];}   // unit vector from the foot of the access toward the platform
function stair(M,a,pl){const lo=a.lo,hi=a.hi,d=accessDir(pl,a),H=a.height,run=d[0]!==0,L=run?hi[0]-lo[0]:hi[1]-lo[1],W=run?hi[1]-lo[1]:hi[0]-lo[0];
 const base=run?(d[0]>0?lo[0]:hi[0]):(d[1]>0?lo[1]:hi[1]);const sgn=run?d[0]:d[1];const mid=run?(lo[1]+hi[1])/2:(lo[0]+hi[0])/2;
 const Pt=(t,z,w)=>run?[base+sgn*t,mid+w,z]:[mid+w,base+sgn*t,z];const N=Math.max(2,Math.round(H/190)),col=hex('#aab3bf'),tr=hex('#8d96a3');
 for(const w of [-W/2+30,W/2-30]){M.cyl(Pt(0,0,w),Pt(L,H-40,w),42,42,col,8,true);M.cyl(Pt(0,1000,w),Pt(L,H+1000-40,w),20,20,col,8,true);for(let k=1;k<N;k+=3)M.cyl(Pt(L*k/N,H*k/N,w),Pt(L*k/N,H*k/N+1000,w),16,16,col,6,true);}
 for(let k=1;k<=N;k++){const t0=L*(k-1)/N,t1=L*k/N,z=H*k/N;const A=Pt(t0,z,-W/2+30),B=Pt(t1,z-40,W/2-30);
  M.box([Math.min(A[0],B[0]),Math.min(A[1],B[1]),z-40],[Math.max(A[0],B[0]),Math.max(A[1],B[1]),z],tr);}}
function ladder(M,a,pl){const lo=a.lo,hi=a.hi,H=a.height,ax=(hi[0]-lo[0])>=(hi[1]-lo[1]);const cx=(lo[0]+hi[0])/2,cy=(lo[1]+hi[1])/2,W=ax?hi[0]-lo[0]:hi[1]-lo[1],steel=hex('#c9ced6');
 const P=(w,z,o)=>ax?[cx+w,cy+(o||0),z]:[cx+(o||0),cy+w,z];
 for(const w of [-W/2+40,W/2-40])M.cyl(P(w,0),P(w,H+1000),25,25,steel,8,true);
 for(let z=300;z<H;z+=300)M.cyl(P(-W/2+40,z),P(W/2-40,z),14,14,steel,6,true);
 if(H>2300){for(let z=2300;z<H+900;z+=700)M.cyl(P(0,z,-40),P(0,z+18,-40),Math.max(W,400)*0.62,Math.max(W,400)*0.62,hex('#9aa4b0'),20,false);
  for(const w of [-W*0.42,0,W*0.42])M.cyl(P(w,2300,-40-W*0.5),P(w,H+900,-40-W*0.5),12,12,hex('#9aa4b0'),6,true);}}
function steelPart(M,e){const id=e.id,lo=e.lo,hi=e.hi;
 const pm=/^((?:PL|DK)-\d+)-(RAIL\d+|DECK|STAIR|LADDER)$/.exec(id);
 if(pm){const pl=(D.platforms||[]).find(p=>p.id===pm[1]);
  if(pm[2].startsWith('RAIL')){handrail(M,lo,hi);return;}
  if(pm[2]==='DECK'){M.box(lo,hi,hex('#9aa5b4'));return;}
  if(pm[2]==='STAIR'&&pl&&pl.access){stair(M,pl.access,pl);return;}
  if(pm[2]==='LADDER'&&pl&&pl.access){ladder(M,pl.access,pl);return;}}
 M.box(lo,hi,hex(/^RK-X/.test(id)?'#8a96ac':'#74829a'));}
const SD={'up':[0,0,1],'down':[0,0,-1],'+x':[1,0,0],'-x':[-1,0,0],'+y':[0,1,0],'-y':[0,-1,0]};
function flange(M,c,d,r,th,col){M.cyl(V3.sub(c,V3.mul(d,th/2)),V3.add(c,V3.mul(d,th/2)),r,r,col,18,true);}
function branch(M,v,l){const p=v.pos,up=v.kind!=='drain'&&(v.tap_z==null||v.tap_z>=p[2]),dz=up?1:-1,rr=Math.max(14,(v.nps||0.75)*25.4/2),top=(v.tap_z==null?p[2]+l.r+150*dz:v.tap_z)+dz*150,col=hex('#cfd5dc');
 M.cyl([p[0],p[1],p[2]],[p[0],p[1],top],rr,rr,col,10,true);M.cyl([p[0],p[1],top-dz*60],[p[0],p[1],top-dz*140],rr*1.2,rr*2.2,hex('#d9553f'),10,true);M.cyl([p[0],p[1],top-dz*140],[p[0],p[1],top-dz*220],rr*2.2,rr*1.2,hex('#d9553f'),10,true);
 flange(M,[p[0],p[1],top],[0,0,dz],rr*2.1,18,col);M.cyl([p[0],p[1],top],[p[0],p[1],top+dz*30],rr*1.7,rr*1.7,hex('#9aa4b0'),12,true);}
function build(){const M=new Mesh(),T=[],Dm=new Mesh();
 D.equipment.forEach(e=>{equipment(M,e);T.push([[(e.lo[0]+e.hi[0])/2,(e.lo[1]+e.hi[1])/2,e.hi[2]+250],e.id]);
  e.nozzles.forEach(n=>{const d={'+x':[1,0,0],'-x':[-1,0,0],'+y':[0,1,0],'-y':[0,-1,0],'+z':[0,0,1],'-z':[0,0,-1]}[n.d]||[0,0,1];const r=Math.max(40,(n.nps||4)*25.4/2*1.15);
   M.cyl(V3.sub(n.p,V3.mul(d,40)),V3.add(n.p,V3.mul(d,60)),r,r,hex('#d9dee5'),14,true);flange(M,V3.add(n.p,V3.mul(d,70)),d,r*1.45,28,hex('#b9c0c9'));});});
 (D.steel||[]).forEach(e=>steelPart(M,e));
 D.lines.forEach((l,i)=>{const col=hex(colors[i%8]);const P=l.points;
  {const tk=l.takeoff||l.r*3,n=P.length-1,ins=l.insulation?col.map(x=>x*0.55+0.3):null;
   for(let k=0;k<n;k++){const a=P[k],b=P[k+1],d=V3.norm(V3.sub(b,a)),s0=k>0?tk:0,s1=k<n-1?tk:0,A=V3.add(a,V3.mul(d,s0)),B=V3.sub(b,V3.mul(d,s1));
    if(V3.len(V3.sub(B,A))>0.5&&V3.dot(V3.sub(B,A),d)>0){M.cyl(A,B,l.r,l.r,col,16,true);if(ins)M.cyl(A,B,l.r+l.insulation,l.r+l.insulation,ins,16,true);}}
   for(let k=1;k<n;k++){const u=V3.norm(V3.sub(P[k],P[k-1])),v=V3.norm(V3.sub(P[k+1],P[k])),ax=V3.cross(u,v);if(V3.len(ax)<1e-6){M.sphere(P[k],l.r,col,10);continue;}
    const axn=V3.norm(ax),c0=V3.add(V3.sub(P[k],V3.mul(u,tk)),V3.mul(v,tk)),arc=[];
    for(let j=0;j<=14;j++){const th=j/14*Math.PI/2;arc.push(V3.add(c0,V3.add(V3.mul(v,-tk*Math.cos(th)),V3.mul(u,tk*Math.sin(th)))));}
    M.sweep(arc,l.r,col,16,axn);if(ins)M.sweep(arc,l.r+l.insulation,ins,16,axn);}}

  l.valves.forEach((v,vi)=>{const c=v[1];let best=null,bd=1e18;for(let k=0;k<P.length-1;k++){const a=P[k],b=P[k+1],ab=V3.sub(b,a),L2=V3.dot(ab,ab)||1;let t=Math.max(0,Math.min(1,V3.dot(V3.sub(c,a),ab)/L2));const q=V3.add(a,V3.mul(ab,t)),dd=V3.len(V3.sub(q,c));if(dd<bd){bd=dd;best=ab;}}
   const d=V3.norm(best||[1,0,0]),r=l.r,vc=hex(/check/.test(v[0])?'#e6c04a':/ball|plug/.test(v[0])?'#d9553f':'#e8b020');
   M.cyl(V3.sub(c,V3.mul(d,r*2.2)),c,r*0.9,r*1.9,vc,16,true);M.cyl(c,V3.add(c,V3.mul(d,r*2.2)),r*1.9,r*0.9,vc,16,true);
   for(const sg of [-1,1])flange(M,V3.add(c,V3.mul(d,sg*r*2.25)),d,r*1.75,Math.max(18,r*0.28),hex('#b9c0c9'));
   if(!/check/.test(v[0])){const sd=SD[(l.valve_stems||[])[vi]]||SD.up,SL=250+35*(l.nps||4),hw=Math.max(90,r*1.8);
    M.cyl(c,V3.add(c,V3.mul(sd,SL)),r*0.28,r*0.28,hex('#444'),8,true);M.cyl(V3.add(c,V3.mul(sd,SL-14)),V3.add(c,V3.mul(sd,SL+14)),hw,hw,hex('#c33'),18,true);
    M.cyl(V3.add(c,V3.mul(sd,r*1.4)),V3.add(c,V3.mul(sd,r*2.4)),r*0.9,r*0.55,vc,12,true);}});
  [P[0],P[P.length-1]].forEach((q,k)=>{const a=k?P[P.length-2]:P[1],dd=V3.norm(V3.sub(q,a));flange(M,V3.sub(q,V3.mul(dd,40)),dd,l.r*1.7,Math.max(18,l.r*0.3),hex('#b9c0c9'));});
  (l.vents_drains||[]).forEach(v=>branch(M,v,l));
 });
 const SC={rest:'#7ddc7d',guide:'#ffd54f',anchor:'#ff6b6b',riser_guide:'#4dd0e1',hanger:'#ce93d8',spring:'#66bb6a',constant:'#26a69a',snubber:'#ec407a'};
 const S=new Mesh();(D.supports||[]).forEach(s=>{const c=hex(SC[s.kind]||'#7ddc7d');
  const L=D.lines.find(x=>x.id===s.line),pr=L?L.r:60,hw=Math.max(110,pr*1.15);const sb=s.p[2]-pr-100;S.box([s.p[0]-hw,s.p[1]-hw,sb],[s.p[0]+hw,s.p[1]+hw,s.p[2]-pr],c);
  if(s.base_z!=null&&sb-s.base_z>1){const q=s.mounting==='stanchion'?125:55;S.box([s.p[0]-q,s.p[1]-q,s.base_z],[s.p[0]+q,s.p[1]+q,sb],hex('#8791a0'));}});
  const DT=D.detail||{};
 (DT.members||[]).forEach(m=>Dm.box(m.lo,m.hi,hex(m.kind==='rack stringer'?'#6a7890':'#7b8aa3')));
 (DT.plates||[]).forEach(p=>Dm.box(p.lo,p.hi,hex(p.kind==='base plate'?'#a89c7a':p.kind==='gusset'?'#c9b25a':'#bfa84e')));
 (DT.braces||[]).forEach(b=>{const w=Math.max(50,b.w);Dm.cyl(b.a,b.b,w*0.5,w*0.5,hex(b.section==='NONE'?'#ff4d4d':'#d6a84a'),4,true);});
 const AX=[[1,0,0],[0,1,0],[0,0,1]];
 (DT.bolts||[]).forEach(q=>{const a=AX[q[3]],p=[q[0],q[1],q[2]],d=q[4],h=q[5];Dm.cyl(V3.sub(p,V3.mul(a,h/2)),V3.add(p,V3.mul(a,h/2)),d/2,d/2,hex('#4a4f57'),8,true);
   Dm.cyl(V3.add(p,V3.mul(a,h/2-d*0.8)),V3.add(p,V3.mul(a,h/2)),d*0.9,d*0.9,hex('#5b616b'),6,true);});
 (D.chainwheels||[]).forEach(c=>{const l=D.lines.find(x=>x.id===c.line);const nps=l?l.nps:4,r=l?l.r:100,p=c.pos,hz=p[2]+250+35*nps,hw=Math.max(160,r*2.2);
   Dm.cyl([p[0],p[1],p[2]+r],[p[0],p[1],hz],r*0.28,r*0.28,hex('#444'),8,true);Dm.cyl([p[0],p[1],hz-12],[p[0],p[1],hz+12],hw,hw,hex('#c33'),20,true);
   const ch=c.chain||{dir:[0,1],offset_mm:hw*0.9,guide_mm:0};const gz=1000,dr=ch.dir,pr=[-dr[1],dr[0]],off=ch.offset_mm,top=hz-hw*0.3;
   if(ch.guide_mm>0)Dm.cyl([p[0]+dr[0]*hw*0.9,p[1]+dr[1]*hw*0.9,top],[p[0]+dr[0]*off,p[1]+dr[1]*off,top],8,8,hex('#6b7480'),6,true);
   for(const s of [-1,1]){const q=[p[0]+dr[0]*off+pr[0]*s*18,p[1]+dr[1]*off+pr[1]*s*18];Dm.cyl([q[0],q[1],top],[q[0],q[1],gz],4,4,hex(ch.ok===false?'#ff4d4d':'#9aa0a8'),4,true);}
   Dm.sphere([p[0]+dr[0]*off,p[1]+dr[1]*off,gz-30],40,hex('#9aa0a8'),6);});
 const SV={};const SL=D.svc_layers||{};for(const k of Object.keys(SL)){const m=new Mesh(),ly=SL[k];(ly.boxes||[]).forEach(b=>m.box(b[0],b[1],hex(b[2])));
  (ly.paths||[]).forEach(p=>{const q=p[0],r=p[1],col=hex(p[2]);for(let i=0;i+1<q.length;i++)m.cyl(q[i],q[i+1],r,r,col,8,true);});SV[k]=m;}
 return {M,S,T,Dm,SV};}
let G=null,gp=null,progs={};
function mkbuf(m){const mk=(arr)=>{const b=gl.createBuffer();gl.bindBuffer(gl.ARRAY_BUFFER,b);gl.bufferData(gl.ARRAY_BUFFER,new Float32Array(arr),gl.STATIC_DRAW);return b;};return {p:mk(m.p),n:mk(m.n),c:mk(m.c),cnt:m.p.length/3};}
function sh(t,src){const s=gl.createShader(t);gl.shaderSource(s,src);gl.compileShader(s);return s;}
const all=[...D.equipment.flatMap(e=>[e.lo,e.hi]),...D.lines.flatMap(l=>l.points),...(D.steel||[]).flatMap(e=>[e.lo,e.hi])];
const mn=[0,1,2].map(i=>Math.min(...all.map(p=>p[i]))),mx=[0,1,2].map(i=>Math.max(...all.map(p=>p[i])));
const ctr=mn.map((v,i)=>(v+mx[i])/2),span=Math.max(...mx.map((v,i)=>v-mn[i]));
let az=-0.9,el=0.5,dist=span*1.25,pan=[0,0,0],drag=null;
const show={steel:true,sup:true,tags:true,det:true};
document.getElementById('hud').innerHTML='<b>'+D.name+'</b><br><span class="'+(D.stamp.includes('PASSED')?'ok':'bad')+'">'+D.stamp+'</span><br>drag: orbit · shift+drag: pan · wheel: zoom';
document.getElementById('leg').innerHTML=D.lines.map((l,i)=>'<div><span style="color:'+colors[i%8]+'">&#9632;</span> '+l.id+' ('+l.nps+'")</div>').join('')+
 '<hr><label><input type="checkbox" id="k1" checked> supports</label><label><input type="checkbox" id="k3" checked> steel detail</label><label><input type="checkbox" id="k2" checked> labels</label>'+Object.keys(D.svc_layers||{}).map(k=>'<label><input type="checkbox" class="kv" data-k="'+k+'" checked> '+D.svc_layers[k].label+'</label>').join('');
for(const k of Object.keys(D.svc_layers||{}))show['v_'+k]=true;
function mat4mul(a,b){const o=new Array(16).fill(0);for(let i=0;i<4;i++)for(let j=0;j<4;j++)for(let k=0;k<4;k++)o[j*4+i]+=a[k*4+i]*b[j*4+k];return o;}
function persp(f,asp,n,fa){const t=1/Math.tan(f/2);return [t/asp,0,0,0,0,t,0,0,0,0,(fa+n)/(n-fa),-1,0,0,2*fa*n/(n-fa),0];}
function lookAt(e,c,u){const f=V3.norm(V3.sub(c,e)),s=V3.norm(V3.cross(f,u)),uu=V3.cross(s,f);return [s[0],uu[0],-f[0],0,s[1],uu[1],-f[1],0,s[2],uu[2],-f[2],0,-V3.dot(s,e),-V3.dot(uu,e),V3.dot(f,e),1];}
function cam(){const t=V3.add(ctr,pan),e=[t[0]+dist*Math.cos(el)*Math.cos(az),t[1]+dist*Math.cos(el)*Math.sin(az),t[2]+dist*Math.sin(el)];
 const asp=cv.width/cv.height;return {vp:mat4mul(persp(0.7,asp,span*0.01,span*12),lookAt(e,t,[0,0,1])),eye:e};}
function setup(){const vs='attribute vec3 p,n,c;uniform mat4 vp;varying vec3 vn,vc,vp3;void main(){vn=n;vc=c;vp3=p;gl_Position=vp*vec4(p,1.);}';
 const fs='precision mediump float;varying vec3 vn,vc,vp3;uniform vec3 eye;void main(){vec3 n=normalize(vn);vec3 v=normalize(eye-vp3);if(dot(n,v)<0.)n=-n;vec3 L=normalize(vec3(.45,-.35,.85));float d=max(dot(n,L),0.);float h=.5+.5*n.z;float sp=pow(max(dot(reflect(-L,n),v),0.),24.)*.25;vec3 col=vc*(.28+.30*h+.62*d)+sp;gl_FragColor=vec4(col,1.);}';
 const pr=gl.createProgram();gl.attachShader(pr,sh(gl.VERTEX_SHADER,vs));gl.attachShader(pr,sh(gl.FRAGMENT_SHADER,fs));gl.linkProgram(pr);gl.useProgram(pr);gp=pr;
 const g=build();G={m:mkbuf(g.M),s:mkbuf(g.S),d:mkbuf(g.Dm),T:g.T,v:{}};for(const k of Object.keys(g.SV))G.v[k]=mkbuf(g.SV[k]);
 const gm=new Mesh(),gs=Math.ceil(span/12/1000)*1000;const z0=mn[2]-5;for(let x=Math.floor((mn[0]-gs)/gs)*gs;x<=mx[0]+gs;x+=gs)gm.box([x-8,mn[1]-gs,z0-6],[x+8,mx[1]+gs,z0],[.2,.27,.3]);
 for(let y=Math.floor((mn[1]-gs)/gs)*gs;y<=mx[1]+gs;y+=gs)gm.box([mn[0]-gs,y-8,z0-6],[mx[0]+gs,y+8,z0],[.2,.27,.3]);G.g=mkbuf(gm);}
function drawBuf(b,c){for(const [nm,k] of [['p','p'],['n','n'],['c','c']]){const loc=gl.getAttribLocation(gp,nm);gl.bindBuffer(gl.ARRAY_BUFFER,b[k]);gl.enableVertexAttribArray(loc);gl.vertexAttribPointer(loc,3,gl.FLOAT,false,0,0);}gl.drawArrays(gl.TRIANGLES,0,b.cnt);}
function draw(){if(!gl)return;const dpr=window.devicePixelRatio||1;cv.width=innerWidth*dpr;cv.height=innerHeight*dpr;gl.viewport(0,0,cv.width,cv.height);
 gl.clearColor(.063,.082,.11,1);gl.enable(gl.DEPTH_TEST);gl.clear(gl.COLOR_BUFFER_BIT|gl.DEPTH_BUFFER_BIT);const c=cam();
 gl.uniformMatrix4fv(gl.getUniformLocation(gp,'vp'),false,new Float32Array(c.vp));gl.uniform3fv(gl.getUniformLocation(gp,'eye'),new Float32Array(c.eye));
 drawBuf(G.g);drawBuf(G.m);if(show.sup)drawBuf(G.s);if(show.det)drawBuf(G.d);for(const k of Object.keys(G.v))if(show['v_'+k])drawBuf(G.v[k]);
 const tg=document.getElementById('tags');tg.innerHTML='';if(show.tags)G.T.forEach(t=>{const q=c.vp,p=t[0],w=q[3]*p[0]+q[7]*p[1]+q[11]*p[2]+q[15];if(w<=0)return;
  const x=(q[0]*p[0]+q[4]*p[1]+q[8]*p[2]+q[12])/w,y=(q[1]*p[0]+q[5]*p[1]+q[9]*p[2]+q[13])/w;const d=document.createElement('div');d.className='tg';d.textContent=t[1];d.style.left=((x*.5+.5)*innerWidth)+'px';d.style.top=((1-(y*.5+.5))*innerHeight)+'px';tg.appendChild(d);});}
if(gl){setup();
 document.getElementById('k1').onchange=e=>{show.sup=e.target.checked;draw();};document.getElementById('k3').onchange=e=>{show.det=e.target.checked;draw();};document.getElementById('k2').onchange=e=>{show.tags=e.target.checked;draw();};document.querySelectorAll('.kv').forEach(c=>c.onchange=e=>{show['v_'+c.dataset.k]=c.checked;draw();});
 cv.onmousedown=e=>drag={x:e.clientX,y:e.clientY,s:e.shiftKey};onmouseup=()=>drag=null;
 onmousemove=e=>{if(!drag)return;const dx=e.clientX-drag.x,dy=e.clientY-drag.y;drag.x=e.clientX;drag.y=e.clientY;
  if(drag.s){const k=dist*0.0012;pan[0]+=(-Math.sin(az)*dx*k)+(Math.cos(az)*dy*k*Math.sin(el))*0;pan[1]+=Math.cos(az)*dx*k;pan[2]+=dy*k;}else{az-=dx*0.008;el=Math.max(-1.5,Math.min(1.5,el+dy*0.008));}draw();};
 cv.onwheel=e=>{e.preventDefault();dist*=e.deltaY<0?0.9:1.1;draw();};onresize=draw;draw();}
</script></body></html>"""
