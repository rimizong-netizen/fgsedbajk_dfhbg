import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.chdir(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import numpy as np, cv2
from farm.minigame.shapes import ShapesModel, PhaseDetector, LieEngine, pick_aim

fail=[]
def chk(c,m):
    print(("  [OK] " if c else "  [!!] ")+m)
    if not c: fail.append(m)

print("① 模型加载与类别")
m = ShapesModel({}, log=lambda s: None)
chk(m.sess is not None, "ORT 会话已建立")
chk(m.names.get(0) == "camo_target", f"类别 {m.names}")
chk((m.in_h, m.in_w) == (512, 768), f"输入 {m.in_h}x{m.in_w}")

print("② letterbox 还原（把检测框坐标换回原图）")
frame = np.zeros((1080,1920,3), np.uint8)
lb, r, dw, dh = m._letterbox(frame)
chk(lb.shape == (512,768,3), f"画布 {lb.shape}")
chk(abs(r - min(768/1920, 512/1080)) < 1e-6, f"缩放比 {r:.4f}")

print("③ 瞄准点模式")
det = {"x":100,"y":200,"w":200,"h":100}
chk(pick_aim(det,"center")==(200,250), f"center -> {pick_aim(det,'center')}")
chk(pick_aim(det,"top")[1] < 250, f"top -> {pick_aim(det,'top')}")
chk(pick_aim(det,"left")[0] < 200, f"left -> {pick_aim(det,'left')}")
chk(pick_aim(det,"right")[0] > 200, f"right -> {pick_aim(det,'right')}")
chk(pick_aim(det,"center",(5,-5))==(205,245), "offset 生效")

print("④ 阶段模板（文件缺失时不应崩）")
pd = PhaseDetector({}, log=lambda s: None)
chk(pd.score(None) == 0.0, "None 帧返回 0")

print("⑤ LieEngine：没有指针时只检测不动作")
eng = LieEngine({"conf":0.35}, log=lambda s: None)
out = eng.step(np.zeros((1080,1920,3),np.uint8), None, respect_phase=False)
chk(out["moved"] is False, "无指针不移动")
chk(eng.stats["frames"] == 1, f"帧计数 {eng.stats['frames']}")

print("⑥ 越界拦截（瞄准点在屏幕外 -> 不移动）")
class P:
    class inj: screen_w, screen_h = 1920, 1080
    def __init__(self): self.calls=0
    def absolute_frame(self,x,y): self.calls+=1
p=P()
eng2 = LieEngine({"conf":0.05}, log=lambda s: None)
eng2.model.detect = lambda f: [{"x":2000,"y":100,"w":50,"h":50,"cx":2025,"cy":125,"conf":0.9}]
out = eng2.step(np.zeros((1080,1920,3),np.uint8), p, respect_phase=False)
chk(out["moved"] is False and p.calls == 0, "越界被拦，未移动")

print("⑦ 正常目标 -> 走 absolute_frame")
p2=P()
eng3 = LieEngine({"conf":0.05}, log=lambda s: None)
eng3.model.detect = lambda f: [{"x":900,"y":500,"w":60,"h":60,"cx":930,"cy":530,"conf":0.9}]
out = eng3.step(np.zeros((1080,1920,3),np.uint8), p2, respect_phase=False)
chk(out["moved"] and p2.calls == 1, f"移动 1 次（{p2.calls}）")

print()
print("过测谎验收 PASS" if not fail else f"过测谎验收 FAIL ({len(fail)} 项)")
sys.exit(0 if not fail else 1)
