"""Regenerate the three Isaac Sim figures with /usr/bin/python3 -IB make_figures.py."""
import csv
import hashlib
import json
from pathlib import Path

import cv2
import matplotlib as mpl
mpl.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
from PIL import Image

OUT = Path(__file__).resolve().parent
AUDITS = OUT.parents[3] / "HISTORY/audits"
MAIN = AUDITS / "EGO4P4_directional_main_20261121"
VIDEO = AUDITS / "EGO4P4_fifo5_video_20261121"
CASES = ("r05", "hangar")
NAMES = ("R05 Cloud", "四门机库")
FRAME = {"r05": 355, "hangar": 47}
BLUE, TEAL, AMBER, MUTED = "#22528d", "#168070", "#b15120", "#787f83"
mpl.rcParams.update({
    "font.family": ["Noto Sans CJK JP", "DejaVu Sans"],
    "font.size": 9, "axes.spines.top": False, "axes.spines.right": False,
    "axes.edgecolor": "#92989a", "axes.linewidth": 0.65,
    "xtick.major.width": 0.6, "ytick.major.width": 0.6,
    "axes.unicode_minus": False, "pdf.fonttype": 3,
})


def read_json(path):
    return json.loads(path.read_text())


def read_csv(path):
    with path.open(newline="") as stream:
        return list(csv.DictReader(stream))


def column(records, key):
    return np.array([float(row[key]) for row in records])


def speed_norm(rows):
    return np.linalg.norm(np.array([column(rows, key) for key in ("vx", "vy", "vz")]), axis=0)


def make_frames():
    panels = []
    releases = read_json(VIDEO / "live/observer_identity.json")["releases"]
    assert releases["official"]["sha256"] == releases["observed"]["sha256"]
    for case in CASES:
        video, = (VIDEO / "live/flights").glob(f"*/simulation/{case}_live.mp4")
        verified = read_json(video.parents[1] / "live_verification.json")
        assert verified["video_sha256"] == hashlib.sha256(video.read_bytes()).hexdigest()
        assert verified["controller_sha256"] == releases["official"]["sha256"]
        frames = read_csv(video.parent / "live_frames.csv")
        index = FRAME[case]
        record = frames[index]
        assert int(record["frame"]) == index
        capture = cv2.VideoCapture(str(video))
        try:
            capture.set(cv2.CAP_PROP_POS_FRAMES, index)
            ok, bgr = capture.read()
            assert ok and round(capture.get(cv2.CAP_PROP_POS_FRAMES)) == index + 1
            image = Image.fromarray(cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB))
            # Omit the archival recording banner. Preserve the in-flight telemetry strip.
            panels.append(image.crop((0, 54, image.width, image.height)))
        finally:
            capture.release()
        print(f'{case}: frame {index}, {record["simulation_s"]} s, {float(record["speed"]):.2f} m/s')
    w, h = panels[0].size
    assert panels[1].size == (w, h)
    canvas = Image.new("RGB", (2*w+16, h), "white")
    for i, panel in enumerate(panels):
        canvas.paste(panel, (i*(w+16), 0))
    canvas.save(OUT / "flight_frames.jpg", quality=95, subsampling=0)


def make_plots():
    main = read_json(MAIN / "verification.json")
    profiles, pax = plt.subplots(2, 2, sharex="col", sharey="row", figsize=(6.38, 3.30))
    latency, lax = plt.subplots(1, 2, sharey=True, figsize=(6.38, 2.61))
    profiles.subplots_adjust(left=.112, right=.985, bottom=.16, top=.9, wspace=.14, hspace=.2)
    latency.subplots_adjust(left=.12, right=.985, bottom=.30, top=.86, wspace=.14)
    for i, case in enumerate(CASES):
        sim = MAIN / "flights" / main[case]["run"] / "simulation"
        traj = read_csv(sim / "trajectory.csv")
        current = read_csv(sim / "controller.csv")
        assert len(current) == main[case]["decisions"]
        t = column(traj, "t")
        steps = column(current, "step").astype(int)
        assert np.array_equal(steps, np.arange(1, len(current)+1))
        assert all(r["flowbox_valid"] == "1" and r["flowbox_source"] == "route" for r in current)
        e = 100 * np.hypot(column(current, "flowbox_normal_m"), column(current, "flowbox_binormal_m"))
        s = speed_norm(traj)
        vax, eax = pax[:,i]
        vax.plot(t, s, linewidth=1.2, color=BLUE)
        # Lateral errors are computed from the state fed in at each control step,
        # before the simulation applies that step's velocity command.
        eax.plot(t[steps-1], e, linewidth=1.05, color=TEAL)
        vax.set(ylim=(-.4, 13.0), yticks=[0,4,8,12], title=NAMES[i])
        xmax = 28 if case == "r05" else 5.2
        eax.set(xlim=(-.008*xmax,xmax), ylim=(-.1,4.), yticks=[0,1,2,3,4],
                xticks=np.arange(0,26,5) if case == "r05" else np.arange(6), xlabel="仿真时间 (s)")
        for axis in (vax, eax):
            axis.grid(axis="y", linewidth=.45, color="#d5dbdc")
            axis.set_axisbelow(True)
        if not i:
            vax.set_ylabel("速度 (m/s)")
            eax.set_ylabel("横向误差 (cm)")
        print(f"{case}: {len(current)} decisions, error peak {e.max():.3f} cm, mean {e.mean():.3f} cm")

        ax = lax[i]
        all_ms = column(current, "step_compute_ns") * 1e-6
        requested = column(current, "field_attempted") == 1
        assert requested.sum() == main[case]["grid_solves"]
        assert np.allclose([all_ms.mean(), np.percentile(all_ms,99), all_ms.max()],
                           [main[case][k] for k in ("mean_ms","p99_ms","max_ms")])
        for selection, label, color in ((~requested,"本拍未求场",TEAL), (requested,"本拍求场",AMBER)):
            ms = np.sort(all_ms[selection])
            ax.step(ms, 100*np.arange(1,len(ms)+1)/len(ms), where="post",label=label,color=color,linewidth=1.45)
        ax.axvline(5,ls=(0,(3,2)),lw=1.,color=MUTED,label="5 ms 阈值")
        ax.set(title=NAMES[i], xlabel="整拍决策耗时 (ms)",xlim=(0,5.2),ylim=(-1,104),
               yticks=[0,25,50,75,100],xticks=np.arange(6))
        ax.grid(axis="y",color="#d5dbdc",linewidth=.45)
        ax.set_axisbelow(True)
    lax[0].set_ylabel("组内累计占比 (%)")
    handles, labels = lax[0].get_legend_handles_labels()
    latency.legend(handles, labels, loc="lower center", frameon=False, ncol=3,
                   handlelength=1.7, columnspacing=1.3, bbox_to_anchor=(.54,0))
    for figure, name in ((profiles,"flight_profiles"),(latency,"decision_latency")):
        figure.savefig(OUT/(name+".pdf"),metadata={"CreationDate":None,"ModDate":None})
        plt.close(figure)


if __name__=="__main__":
    make_frames()
    make_plots()
