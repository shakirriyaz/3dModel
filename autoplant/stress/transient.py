"""Time-history analysis (modal superposition with mode-acceleration static correction) and water hammer.

Events (project.transients, each a dict with `id`, `type` and its data):
* valve_closure : water hammer from closing a valve. `line`, `valve` (index in the line's valve list, default last) or `s` (mm along the line),
                  `closure_s` (linear closure time), `velocity_ms` (flow speed before closure), optional `bulk_modulus_mpa`, `density`.
* force_history : a force-time table at a point: `line`, `s` (mm), `axis` x|y|z, `table` [[t s, F N], ...]  (slug flow, relief thrust ramp, ...).
* base_acceleration : ground motion: `axis` x|y|z, `table` [[t s, a g], ...].

Water hammer model (single line, upstream boundary = start nozzle = constant-pressure reservoir that reflects with -1, valve = closed end that reflects +1):
the pressure rise of a closing valve (Joukowsky: dP = rho a v for closure within 2L/a, reduced automatically by the superposition of the reflected wave for slower
closure) travels upstream at the wave speed a and reflects at both ends with friction damping `wh_damping` per pass. Unbalanced pressure forces act on each
bend upstream of the valve, F = p A (d_in - d_out), and on the closed valve, F = p A d_flow; the pipe responds dynamically.
NOT modelled: fluid-structure interaction (pipe motion feeding back to the pressure), column separation / cavitation, branches and pumps, the downstream
(negative) wave, nonlinear valve characteristics, line friction beyond the simple damping.
Responses are the maximum over time of the stress (added to the sustained stress, like the response-spectrum result) and of the support reactions."""
from __future__ import annotations
import math
import numpy as np
from . import modal as M

G_MM = 9810.0


def wave_speed(bulk_mpa, density, E_mpa, d_in, wall) -> float:
    """Korteweg: a = sqrt(K/rho) / sqrt(1 + K D / (E t))   (pipe anchored against axial movement, thin wall)."""
    k = bulk_mpa * 1e6
    return math.sqrt(k / density) / math.sqrt(1.0 + bulk_mpa * d_in / (E_mpa * wall))


def wave_pressure(s, t, s_v, a, dp, tc, damp=0.0, n_refl=60):
    """Pressure change (same unit as dp) at position s (0..s_v, mm) over times t (s), by superposition of reflected waves."""
    p = np.zeros_like(t)
    sv, s = s_v / 1000.0, s / 1000.0                                 # m
    ramp = (lambda tau: np.clip(tau / tc, 0.0, 1.0)) if tc > 1e-9 else (lambda tau: (tau >= 0).astype(float))
    for n in range(n_refl):
        c = (1.0 - damp) ** n
        p += dp * c * (-1) ** n * ramp(t - (2 * n * sv + (sv - s)) / a)
        p += dp * c * (-1) ** (n + 1) * ramp(t - ((2 * n + 1) * sv + s) / a)
    return p


def table_fn(table):
    tt = np.array([float(r[0]) for r in table])
    vv = np.array([float(r[1]) for r in table])
    return lambda t: np.interp(t, tt, vv, left=0.0, right=0.0)


def newmark_modal(w, zeta, P, dt):
    """Average-acceleration Newmark for independent modes q'' + 2 zeta w q' + w^2 q = P(t); P: (nm, nsteps). Returns q (nm, nsteps)."""
    nm, ns = P.shape
    beta, gam = 0.25, 0.5
    a0, a1, a2, a3, a4, a5 = 1 / (beta * dt * dt), gam / (beta * dt), 1 / (beta * dt), 1 / (2 * beta) - 1, gam / beta - 1, dt * (gam / (2 * beta) - 1)
    c = 2 * zeta * w
    khat = w * w + a0 + a1 * c
    q = np.zeros((nm, ns))
    v = np.zeros(nm)
    acc = P[:, 0].copy()
    qn = np.zeros(nm)
    for k in range(1, ns):
        ph = P[:, k] + a0 * qn + a2 * v + a3 * acc + c * (a1 * qn + a4 * v + a5 * acc)
        qnew = ph / khat
        anew = a0 * (qnew - qn) - a2 * v - a3 * acc
        v = v + dt * ((1 - gam) * acc + gam * anew)
        acc, qn = anew, qnew
        q[:, k] = qn
    return q


def run_history(model: "M.ModalModel", patterns, t, zeta, endinfo, chunk=800):
    """patterns: [(shape (nd,), g (nsteps,))]. endinfo: dict of arrays per element end (A, Z, ii, io, nrm (nE,3), has_nrm).
    Returns {"smax": (nE,), "react_max": (nr,6), "t_peak": s, "q_peak_step": int}."""
    dt = float(t[1] - t[0])
    ns = len(t)
    S_ = np.array([p[0] for p in patterns]).T                       # (nd, nj)
    G = np.array([p[1] for p in patterns])                          # (nj, ns)
    PhiS = model.Phi.T @ S_                                         # (nm, nj)
    q = newmark_modal(model.w, zeta, PhiS @ G, dt)
    C = PhiS / (model.w ** 2)[:, None]
    Qs = np.array([model.Qvec(model.static(S_[:, j])) for j in range(S_.shape[1])]).T          # (ncomp, nj)
    Qm = np.array([model.Qvec(model.Phi[:, i]) for i in range(model.nm)]).T                    # (ncomp, nm)
    ne, nr = model.ne, model.nr
    nE = 2 * ne
    smax = np.zeros(nE)
    rmax = np.zeros((nr, 6))
    best, best_step = -1.0, 0
    A, Z, ii, io, nrm, has = (endinfo[k] for k in ("A", "Z", "ii", "io", "nrm", "has_nrm"))
    for s0 in range(0, ns, chunk):
        sl = slice(s0, min(ns, s0 + chunk))
        Qt = Qs @ G[:, sl] + Qm @ (q[:, sl] - C @ G[:, sl])         # (ncomp, c)
        Qe = Qt[:ne * 8].reshape(nE, 4, -1)
        F, Mg = Qe[:, 0, :], Qe[:, 1:4, :]
        mi = np.where(has[:, None], np.abs(np.einsum("ek,ekc->ec", nrm, Mg)), 0.0)
        mtot2 = (Mg ** 2).sum(axis=1)
        mo = np.sqrt(np.maximum(mtot2 - mi ** 2, 0.0))
        st = np.abs(F) / A[:, None] + np.sqrt((ii[:, None] * mi) ** 2 + (io[:, None] * mo) ** 2) / Z[:, None]
        smax = np.maximum(smax, st.max(axis=1))
        rmax = np.maximum(rmax, np.abs(Qt[ne * 8:]).reshape(nr, 6, -1).max(axis=2))
        k = int(np.argmax(st.max(axis=0)))
        if st.max(axis=0)[k] > best:
            best, best_step = float(st.max(axis=0)[k]), s0 + k
    return {"smax": smax, "react_max": rmax, "t_peak": float(t[best_step]), "peak_stress": best}


def time_grid(duration, dt_wanted, max_steps=20000):
    dt = max(dt_wanted, duration / max_steps)
    n = int(math.ceil(duration / dt)) + 1
    return np.arange(n) * dt


def build_event(ev: dict, ctx: dict):
    """-> (patterns, t, info). ctx: prj, std, model, runs, by, key_to_idx, line_E (E_cold per line id)."""
    prj, std, model = ctx["prj"], ctx["std"], ctx["model"]
    typ, eid = ev.get("type"), ev.get("id", "?")
    fmax = float(model.f_hz[-1])
    fmin = float(model.f_hz[0])
    nd = model.nd
    if typ == "valve_closure":
        from .. import supports as sup
        lid = ev["line"]
        ln, r_ = ctx["by"][lid], ctx["runs"][lid]
        v = float(ev.get("velocity_ms") or 0.0)
        if v <= 0:
            raise ValueError("velocity_ms must be > 0")
        zones = sorted((z0 + z1) / 2 for z0, z1, k, _ in r_.zones if k == "valve")
        if ev.get("s") is not None:
            s_v = float(ev["s"])
        elif zones:
            idx = int(ev.get("valve", -1))
            s_v = zones[idx]
        else:
            raise ValueError("the line has no valve and no position `s` was given")
        if not 0 < s_v < r_.L:
            raise ValueError("valve position outside the line")
        dm = prj.dims(ln)
        di = dm.od - 2 * dm.wall
        rho = float(ev.get("density") or sup.density_for(ln.service, std))
        K = float(ev.get("bulk_modulus_mpa") or std.fluid_bulk_modulus_mpa)
        a = wave_speed(K, rho, ctx["line_E"][lid], di, dm.wall)
        dp_full = rho * a * v / 1e6                                  # MPa
        tc = float(ev.get("closure_s") or 0.0)
        Aflow = math.pi / 4 * di * di
        period = 4 * s_v / 1000.0 / a
        duration = min(max(4 * period + tc, 3.0 / fmin), 10.0)
        dt = min(1.0 / (20.0 * fmax), (tc / 10.0) if tc > 0 else 1e9, 0.02 * period * 0.5)
        t = time_grid(duration, dt)
        pats = []
        sv_node = ctx["key_to_idx"][(lid, round(s_v, 1))]
        pv = wave_pressure(s_v, t, s_v, a, dp_full, tc, std.wh_damping)
        d_leg = np.array(r_.pts[r_.leg_of(s_v) + 1], float) - np.array(r_.pts[r_.leg_of(s_v)], float)
        d_leg /= np.linalg.norm(d_leg)
        sh = np.zeros(nd)
        sh[6 * sv_node:6 * sv_node + 3] = Aflow * d_leg
        pats.append((sh, pv))
        for i in range(1, len(r_.pts) - 1):
            if r_.cum[i] >= s_v - 1.0:
                break
            d_in = np.array(r_.pts[i], float) - np.array(r_.pts[i - 1], float)
            d_out = np.array(r_.pts[i + 1], float) - np.array(r_.pts[i], float)
            d_in /= np.linalg.norm(d_in)
            d_out /= np.linalg.norm(d_out)
            if np.linalg.norm(d_in - d_out) < 1e-9:
                continue
            node = ctx["key_to_idx"].get((lid, round(r_.cum[i], 1)))
            if node is None:
                continue
            sh = np.zeros(nd)
            sh[6 * node:6 * node + 3] = Aflow * (d_in - d_out)
            pats.append((sh, wave_pressure(r_.cum[i], t, s_v, a, dp_full, tc, std.wh_damping)))
        info = {"id": eid, "type": typ, "line": lid, "label": f"WATER HAMMER {eid}", "wave_speed_ms": round(a, 1), "dp_full_bar": round(dp_full * 10, 2),
                "dp_peak_bar": round(float(pv.max()) * 10, 2), "closure_s": tc, "critical_time_s": round(2 * s_v / 1000.0 / a, 4), "duration_s": round(float(t[-1]), 3),
                "valve_s_mm": round(s_v, 1), "velocity_ms": v}
        return pats, t, info
    if typ in ("force_history", "base_acceleration"):
        table = ev.get("table") or []
        if len(table) < 2:
            raise ValueError("table needs at least 2 points")
        tt = [float(r[0]) for r in table]
        if any(b <= a_ for a_, b in zip(tt, tt[1:])) or tt[0] < 0:
            raise ValueError("table times must be increasing and start at 0 or later")
        gfun = table_fn(table)
        dt = min(min(b - a_ for a_, b in zip(tt, tt[1:])) / 5.0, 1.0 / (20.0 * fmax))
        t = time_grid(min(tt[-1] + 3.0 / fmin, 30.0), dt)
        if typ == "force_history":
            lid = ev["line"]
            node = ctx["key_to_idx"][(lid, round(float(ev["s"]), 1))]
            ax = "xyz".index(ev["axis"])
            sh = np.zeros(nd)
            sh[6 * node + ax] = 1.0
            g = gfun(t)
            label = f"FORCE HISTORY {eid}"
        else:
            ax = "xyz".index(ev["axis"])
            sh = np.zeros(nd)
            sh[ax::6] = -model.mass[ax::6]
            sh[list(model.held)] = 0.0
            g = gfun(t) * G_MM
            label = f"BASE MOTION {eid}"
        info = {"id": eid, "type": typ, "line": ev.get("line", ""), "label": label, "duration_s": round(float(t[-1]), 3)}
        return [(sh, g)], t, info
    raise ValueError(f"unknown transient type {typ!r}")
