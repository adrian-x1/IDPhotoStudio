# 自动裁剪几何层重构 — 实施规划

> **状态（2026-08-23 更新）：§5–§9 的解法已被人工验收推翻，由
> [docs/MIDLINE_ANCHOR_PLAN.md](MIDLINE_ANCHOR_PLAN.md) 取代。**
>
> - **仍然有效**：§1–§4 与附录 A 的诊断结论、13 组对称点定义（§6.3）、
>   MediaPipe 姿态矩阵与 head pose 分解（§6.1）、EYE_LINE 重标定（§3）、
>   眼睑轮廓质心作为**纵向**锚点、§8.4 稳定性测试方法与阈值。
> - **已废弃**：§5.2 的自动旋正管线、§6.2 的旋正接线、§6.5 的旋正开关与越界告警、
>   §8.5 把 `facial_axis_residual` 当核心验收门。
>
> **为什么推翻（保留这段负面结论）**：旋正方案完整实现并上线过（14 个提交），
> `facial_axis_residual` 从 5.478/3.745/1.880% 收敛到 0.199/0.177/0.422%，
> 所有数值验收全过。但人工验收判定观感更差 —— **证件照里肩膀在画面内，整幅图旋转
> 把脸摆正的同时把肩线和衣领转歪了**。而 `facial_axis_residual` 只量脸内部 13 组
> 对称点，它根本不知道肩膀在哪。指标一路变好的同时，一个从未被测量的视觉属性在变差。
> 教训：验收指标的覆盖面若小于用户实际观感的覆盖面，指标越漂亮越危险。
>
> 原始状态：已批准，待执行。执行者按 §7 的顺序推进，每步跑一次全量测试再进下一步。
> 本文档自包含，不依赖任何对话上下文。

---

## Context

**问题**：自动裁剪的成片在数值上接近中心，但肉眼能看出"不正" —— 眼睛居中，而鼻/人中/下巴的视觉轴略偏离照片中线。

**已完成的实测诊断结论**（详见附录 A）：

- 根因是 **roll（面内倾斜）被检测出来但从未被应用**。`core/detect.py:151` 算出 `roll_degrees`，`core/crop.py` 的 `calculate_crop_box()` 从头到尾不读它。
- 问题样片 roll = +2.72°，导致成片（295×413）下巴横向偏 **7.2 px = 0.61 mm**。额顶同时朝**反方向**偏 2.9 px —— 这个反号是刚体旋转的特征签名，说明用平移去补下巴是错的方向。
- 现有的水平误差指标 `Ex = |eyeMidpoint.x − cropCenter.x| / IOD` **恒等于 0**，因为 `cropCenter.x` 就是由 `eyeMidpoint.x` 定义的（`core/crop.py:140`）。这是同义反复，所以算法"以为自己很准"。
- 次因：水平锚点用的是**虹膜质心**，随注视方向漂移（实测单眼相对眼眶可偏 ±5.8% 眼宽）。

**目标产出**：一个稳定、可解释、对扰动不敏感的人脸坐标系。**不是**把鼻子/下巴强行拉到中线上 —— 天然不对称必须保留。

---

## 1. Product Behavior

用户打开一张轻微歪头的照片后：

1. 软件自动把头摆正（一次原生分辨率仿射旋正），裁剪框基于摆正后的几何定位；
2. 界面上能看到照片被摆正了，手动拖动裁剪框的手感与现在完全一致；
3. 侧脸（yaw）或抬低头（pitch）超标时给出"建议重拍"提示 —— 这两种姿态是 2D 旋转修不了的；
4. 用户可以在设置里关掉自动旋正，一键回到旧行为；
5. 成片画质与现在无差别。

---

## 2. Constraints

| 约束 | 来源 |
|---|---|
| `core/` 里禁止任何 `PySide6` import | `AGENTS.md:14` |
| mm↔px 转换只允许在 `core/units.py` | `AGENTS.md:20` |
| 排版数量必须求解，不许硬编码 | `AGENTS.md:22` |
| 只装 `onnxruntime`，不要 `onnxruntime-gpu` | `AGENTS.md:19` |
| `PLAN.md` 是只读符号链接，不许改 | `AGENTS.md:7` |
| 测试须绿：`QT_QPA_PLATFORM=offscreen python -u scripts/run_tests.py` | `CONTRIBUTING.md` |
| 提交信息用中文祈使句，无 `fix:`/`feat:` 前缀 | `CONTRIBUTING.md` |
| **提交不加 `Co-Authored-By` 尾注** | 项目硬规则 |
| `v0.3.0` 等既有 tag 不许移动 | 项目硬规则 |
| `samples/` 在 `.gitignore` 里，CI 上拿不到 | 现状 |
| UI 与 CLI 必须保持同构（两条管线都要改） | `idphoto_cli.py` 镜像 `ui/main_window.py` |

**禁止事项**（沿用原始需求）：无 magic number、无下巴补偿、无鼻子补偿、无头发居中、无单样本过拟合、无未经验证的换模型、不得混淆 pose 与 translation、不得只汇报百分比。

---

## 3. Verified Facts

每条都带 Evidence Level 与 Scope。**Scope 之外的使用 = 一条新的未验证假设，必须重新验证。**

**[E3] 项目用的是 MediaPipe Tasks `FaceLandmarker`，输出 478 点（468 face mesh + 10 iris）。**
不存在"轻量 5 点模型"。`assets/models/blaze_face_short_range.tflite` 随包但运行时从不引用。
Scope: 本仓当前 `core/detect.py:44-61` / 2026-08-23。

**[E2] roll 是主因。反旋后 13 组对称点中点的 RMS 残差大幅收敛。**

| 样片 | roll | residual 现状 | 旋正后 | 降幅 |
|---|---|---|---|---|
| 微信…6_290.jpg | −4.09° | 5.48% | **0.23%** | 23.5× |
| Question image.png | +2.72° | 3.75% | **0.40%** | 9.3× |
| 微信…7_290.jpg | +0.76° | 1.88% | 0.93% | 2.0× |
| 微信…8_290.jpg | −0.26° | 1.05% | 0.78% | 1.3× |
| 微信…11_290.jpg | +0.07° | 1.38% | 1.29% | 1.1× |

（单位 % of IOD。**roll 大的样片收敛 9–23×，roll≈0 的样片几乎不变** —— 证明这是几何正确的修正，不是单样本过拟合。）
Scope: 上述 5 张真实照片 / 13 组对称点见 §6.3 / 2026-08-23。
Uncovered: 戴眼镜、刘海遮挡、大侧脸、低分辨率(<600px) 均 Not verified。

**[E2] landmark 精度不是瓶颈，不需要换模型。**
8 变体扰动（原图 / 0.75× / 0.5× / JPEG q90,q75,q60 / 亮度 ×0.9,×1.1）下锚点 x 抖动 0.23–0.53% IOD，比症状（3.75–5.48%）小一个数量级。
Scope: 同上 5 张 / 2026-08-23。

**[E2] 三个独立的 roll 估计互相印证。**
问题样片：外眼角连线 +2.72°、MediaPipe 变换矩阵 2.94°（坐标系符号相反）、13 组对称点中线拟合 2.89°。
变换矩阵的 roll 比两点估计稳定约 1.8×（抖动 0.17–0.39° vs 0.27–0.69°）。
Scope: 同上 / 2026-08-23。

**[E2] ★关键★ "一次仿射直接采样到成片尺寸"会严重混叠 —— 原始需求 §九 的字面执行方案 FAIL。**

在 0.403× 下采样场景（732×1025 crop → 295×413 成片）用合成条纹靶图测折叠高频能量占比：

| 方案 | 混叠 / 现状 | 锐度 / 现状 | 判定 |
|---|---|---|---|
| 现状 crop + LANCZOS | 1.00× | 100.0% | 基准 |
| 单次仿射直采成片 BICUBIC | **6.77×** | 257%(虚高=混叠) | **FAIL** |
| 单次仿射直采成片 BILINEAR | **6.60×** | — | **FAIL** |
| reduce(2) 后仿射 | **6.27×** | — | **FAIL** |
| 超采样 ×2 + LANCZOS | **2.46×** | — | **FAIL** |
| 超采样 ×3 + LANCZOS | 0.65× | 99.5% | PASS |
| **原生尺寸仿射(scale=1) + 现有 LANCZOS** | **0.66×** | **100.3%** | **PASS ★采用★** |
| 同上但用 BILINEAR 旋转 | 0.63× | 80.7% | FAIL(糊) |

**规律**：仿射阶段的输出尺寸必须 ≥ 成片尺寸（即仿射本身不做实质下采样），所有下采样交给带 prefilter 的 LANCZOS。这是奈奎斯特条件，不是经验值。
**推论**：采用「原生尺寸旋正一次 + 下游完全不动」，RGB 总插值 2 次，实测画质与现状等价（锐度 100.3%、混叠更低）。旋转必须用 BICUBIC，BILINEAR 会掉 19% 锐度。
Scope: PIL 11.x / 缩放比 0.403 / roll 2.72° / 2026-08-23。

**[E2] 眼睑轮廓 16 点质心是最佳锚点。**

| 锚点定义 | x 抖动(5 张) | 相对虹膜的 Δy / cropH | 注视依赖 |
|---|---|---|---|
| 虹膜质心（现行） | 0.10–0.53% | 0 | **有**（±5.8% 眼宽） |
| 4 个眼角中点 | 0.26–0.37% | 0.46–0.72% | 无 |
| **16 点眼睑轮廓质心** | **0.26–0.35%** | **0.28–0.39%** | 无 |

眼睑质心与眼角中点抖动相当，但纵向位移更小、更一致（跨度 0.11% vs 0.26%），EYE_LINE 的重标定量更可预测。
Scope: 同上 5 张 / 2026-08-23。

**[E2] EYE_LINE 重标定值 = 0.4235。**
旋正后测得 Δy/cropHeight 均值 0.349%、std 0.041%、range [0.280%, 0.392%]（n=5）。
`EYE_LINE′ = 0.42 + 0.00349 = 0.4235`（保持现有纵向构图不变的等价变换）。
Scope: n=5，**样本量偏小，必须由 §7 步骤 3 的标定脚本在更大集合上复算后才能定稿**。

**[E2] 旋正后裁剪框不越界，但余量可以很小。**
5 张样片旋正后 crop 四角反投影回原图的最小余量：266.6 / 176.4 / 88.1 / 40.7 / **8.5** px，零越界。
**最小的那张只剩 8.5 px** —— 越界检查是必需的，不能省。
Scope: 同上 / 2026-08-23。

**[E1] MediaPipe `output_facial_transformation_matrixes=True` 可直接给出 4×4 头部姿态矩阵**，可分解出 yaw/pitch/roll，无需 PnP、无需额外模型。当前在 `core/detect.py:58` 被显式关闭。
诊断期间已实际用它算出 5 张样片的 yaw/pitch/roll，所以实质接近 E2；但**未在本项目的正式代码路径中跑通**，按 E1 对待。

---

## 4. Remaining Assumptions

| # | 假设 | 证据 | 错了的代价 | 处置 |
|---|---|---|---|---|
| 1 | 打开 `output_facial_transformation_matrixes` 不会显著拖慢检测 | E0 | 小（UI 线程多几十 ms） | 步骤 1 里实测记录耗时，超过 +30% 就退回两点估计 roll |
| 2 | 旋正阈值 1.0° 合适 | E1（由实测 roll 抖动上限 0.69° × ~1.5 推得） | 小（阈值可调） | 直接实现，回归集验证 |
| 3 | 16 点眼睑质心在戴眼镜/刘海样本上同样稳定 | E0 | 中（可能需退回眼角中点） | 步骤 7 扩充回归集时验证 |
| 4 | 用同一矩阵变换 landmark（不重跑检测）精度足够 | E1（刚体变换数学精确） | 小 | 步骤 2 加单测：合成已知角度旋转，矩阵变换结果 vs 重检测结果差异 |
| 5 | 大 roll（>15°）时旋正后边角留白的处理 | E0 | 中 | 步骤 4 定策略：越界即跳过旋正 + 告警 |

---

## 5. Architecture Decision

### 5.1 三个参考实现的对比（调研结论）

| 项目 | 水平锚点 | roll 处理 | 重采样 |
|---|---|---|---|
| **HivisionIDPhotos** (Zeyi-Lin) | face bbox 中心，再用 alpha mask 的左右空隙二次修正 | 两眼连线 `atan2`，阈值 **2°**，`rotate_bound` 绕**图像中心**扩画布旋转，**旋转后重跑一次人脸检测** | 旋转 1 次 + 裁剪 + resize |
| **face-cropper** (tsen-dev) | **16 点眼睑轮廓质心**的左右中点 | 绕**两眼中点**旋转，**landmark 用同一矩阵同步变换，不重检测** | 1 次 warpAffine |
| **ppp** (dpar39, ICAO 合规) | crown–chin 纵轴上按标准比例取点 | **不显式算角度** —— 用 crown−chin 向量当纵轴、其 90° 旋转当横轴，三点对应直接构造仿射 | warpAffine + resize |

**采纳与否决**：

- ✅ 采纳 face-cropper 的**眼睑轮廓质心锚点**和**landmark 同矩阵变换（不重检测）** —— 后者数学精确、零额外推理耗时（本项目 `detect_face` 在 UI 线程同步跑，重检测会卡顿）。
- ✅ 采纳 HivisionIDPhotos 的**低旋正阈值**思路（它用 2°，本项目按实测噪声地板定 1.0°），印证了现有 `abs(roll) > 5.0` 阈值过松。
- ✅ 采纳 ppp 的**几何思想**：把旋转/缩放/平移/裁剪看作一个仿射。但**不采纳它的单次 warpAffine 直采**，因为 [E2] 实测在本项目 0.403× 的缩放比下会引入 6.8× 混叠。
- ❌ **否决 HivisionIDPhotos 的水平锚点方案**：bbox 中心 + alpha 空隙修正，正好踩中本项目明令禁止的两条（face bbox 当最终水平中心、alpha bbox 当主 X 锚）。
- ❌ 否决 HivisionIDPhotos 的「旋转后重跑检测」：多一次推理，且引入新的检测噪声。
- ❌ 否决绕**图像中心**旋转（HivisionIDPhotos）：绕**眼锚点**旋转能保证锚点在旋转下不动，roll 与水平平移天然解耦。

### 5.2 最终管线

```
Image.open → exif_transpose → convert("RGB")          【不变】
  ↓
detect_face(全分辨率 ndarray)                          【改：见 6.1】
  → FaceGeometry{..., eyes_center=眼睑质心, head_pose{yaw,pitch,roll,confidence}}
  → 附带全部 478 点（供旋正与度量使用）
  ↓
┌─ if 自动旋正开启 且 |roll| > 1.0°: ─────────────────┐  【新增：见 6.2】
│   M = rotation_matrix(center=eyes_center, deg=-roll) │
│   四角越界检查                                        │
│     越界 → 跳过旋正，置 insufficient_space 告警        │
│     通过 → source = source.transform(AFFINE, M⁻¹,    │
│                      原生尺寸, resample=BICUBIC)      │
│             landmarks = M @ landmarks   ← 不重检测     │
│             geometry 由新 landmarks 重建               │
└──────────────────────────────────────────────────────┘
  ↓
calculate_crop_box(geometry, ...)   【改：EYE_LINE 0.42→0.4235，其余不变】
  ↓
integer_crop_bounds → source.crop(...)                 【不变】
  ↓
replace_background → render_photo(LANCZOS) → 排版导出    【完全不变】
```

**关键性质**：

- **roll 与水平平移严格解耦**：旋转绕 `eyes_center` 进行，该点在旋转下是不动点，所以旋正不产生任何水平平移；水平定位仍然只由 `eyes_center.x` 决定。
- **横向 / 纵向职责分离**：横向 = `eyes_center.x`（眼部几何）；纵向与缩放 = `face_height`（forehead#10 → chin#152）+ `EYE_LINE`。旋转是刚体变换，`face_height` 保距不变，两者互不干扰。
- **facial midline 只用于 validation**（度量层），绝不参与裁剪框计算 —— 天然不对称必须保留。
- RGB 总插值次数 2 次（旋正 scale=1.0 + 最终 LANCZOS），[E2] 实测画质与现状等价。不旋正时仍是 1 次。

---

## 6. Module Boundaries

### 6.1 `core/detect.py`（改）

- `_get_landmarker()`: `output_facial_transformation_matrixes` **`False` → `True`**（:58）。
- 新增 `HeadPose` dataclass：`yaw: float, pitch: float, roll: float, confidence: float`。
  从 4×4 变换矩阵的旋转子块分解欧拉角。**注意符号约定**：矩阵给出的 roll 与现有外眼角两点估计**符号相反**，必须在单测里锁住约定。
- `eyes_center` 改为 16 点眼睑轮廓质心的左右中点：
  - `_RIGHT_EYE_LID = [33,7,163,144,145,153,154,155,133,173,157,158,159,160,161,246]`
  - `_LEFT_EYE_LID  = [362,382,381,380,374,373,390,249,263,466,388,387,386,385,384,398]`
- `FaceGeometry` 增加 `head_pose: HeadPose`；`roll_degrees` 保留（改为从 head_pose 取，两点估计作为矩阵不可用时的回退）。
- `FaceDetectionResult` 增加 `landmarks: np.ndarray`（478×2，原图像素坐标），供旋正与度量使用。

### 6.2 `core/geometry.py`（新建，纯几何，无 PIL / 无 PySide6）

```python
def rotation_matrix(center: Point, degrees: float) -> tuple[float, ...]   # 2x3 仿射，绕 center 旋转
def invert_affine(m) -> tuple[float, ...]                                 # PIL.transform 需要逆矩阵
def apply_affine(m, points: np.ndarray) -> np.ndarray
def corners_within(box: CropBox, m, image_width, image_height) -> bool     # 四角反投影越界检查
```

放在 `core/` 保证可脱离 UI 单测。**不引入 OpenCV** —— 项目现在没有这个依赖，PIL 的 `Image.transform(AFFINE)` 足够。

### 6.3 `core/metrics.py`（新建，纯度量，无 UI 依赖）

13 组对称点（右, 左），**这组是 §3 表格数字的定义，必须原样使用**：

```python
_SYMMETRIC_PAIRS = [
    (33, 263),   # 外眼角      (133, 362),  # 内眼角      (61, 291),   # 嘴角
    (46, 276),   # 眉外        (105, 334),  # 眉中        (107, 336),  # 眉内
    (234, 454),  # 颊最外      (58, 288),   # 下颌        (172, 397),  # 下颌
    (136, 365),  # 下颌        (150, 379),  # 下颌        (176, 400),  # 下颌
    (132, 361),  # 耳前
]
```

导出的度量（**每个像素量必须同时给归一化值**）：

| 度量 | 归一化口径 |
|---|---|
| `facial_axis_residual` | RMS(对称点中点.x − cropCenter.x) / IOD ← **核心验收指标** |
| `inter_ocular_distance` | px（外眼角 33↔263） |
| `eye_midpoint`, `nose_tip`(#4), `mouth_center`(61/291), `chin`(#152), `forehead`(#10) | 各自偏差同时给 % IOD 与 % cropWidth |
| `facial_midline` | 13 组中点的最小二乘拟合 `x = m·y + c` + 倾角 |
| `head_pose` | yaw / pitch / roll + 置信度 |
| `crop_center`, `crop_width`, `crop_height` | px |

**禁止**只输出像素误差。**禁止**继续用 `Ex = |eyeMidpoint.x − cropCenter.x| / IOD` 作为验收指标 —— 它恒等于 0。

### 6.4 `core/crop.py`（改）

- `EYE_LINE` `0.42` → 由步骤 3 标定脚本产出的值（当前实测 `0.4235`）。**不许手填猜的数**，改动处必须留注释指向标定脚本与样本量。
- `calculate_crop_box()` 函数体本身**不需要改** —— 它接到的已经是旋正后的几何。这正是解耦的体现。
- 顺带修两个已知微瑕（≤0.5px，与主症状无关，但既然动了这块就一起清掉）：
  - `integer_crop_bounds` 被三处独立调用（`ui/main_window.py:1435`、`:1452`、`ui/crop_view.py:124`），口径分叉会静默不一致 → 收敛成单一来源。
  - 量化时先 `round(width)` 再由宽推高（`core/crop.py:79-85`），宽高比偏离目标约 `0.5/height`，随后被 `render_photo` 硬拉伸 → 改为对宽高比误差取最优整数对。

### 6.5 `ui/main_window.py` + `idphoto_cli.py`（改，必须同构）

- 在 `detect_face` 之后、`calculate_crop_box` 之前插入旋正步骤。
- UI：设置项「自动摆正倾斜的头部」（默认**开**），改动后重跑几何、刷新预览。
- 告警重构（`ui/main_window.py:1383-1385`）：
  - **旋正已生效** → 不再提示 roll。
  - **roll 超界无法旋正**（越界）→ 「头部倾斜 X 度且原图余量不足，建议重拍」。
  - **yaw > 5°** → 「面部侧转 X 度，建议正视镜头」（2D 旋转修不了）。
  - **pitch > 5°** → 「头部俯仰 X 度，建议平视镜头」。
  - 5° 阈值取自 ICAO 9303 对证件照头部姿态的常规容差；现有的 `abs(roll) > 5.0` 让实测 2.72°/4.09° 静默通过，必须废弃。

### 6.6 `scripts/debug_overlay.py`（新建，不进主 UI）

输入一张照片，输出一张标注图：裁剪中线、左右眼中心、眼中点、鼻尖、嘴中心、下巴、额顶、facial midline、yaw/pitch/roll、各项归一化残差。仅用于排查与验收，**不进主界面**。

---

## 7. Implementation Order

按序执行，**每步跑一次全量测试再进下一步**。

1. **打开姿态矩阵 + 分解 head pose**。改 `core/detect.py:58`，新增 `HeadPose` 与欧拉角分解。测量并记录检测耗时变化（假设 #1）。此步不改任何裁剪行为，测试应当全绿。
2. **新建 `core/geometry.py`** + 单测。含假设 #4 的验证测试：对样片施加已知角度 θ 的合成旋转，矩阵变换 landmark 的结果 vs 重跑检测的结果，差异需 < 1% IOD。
3. **新建标定脚本** `scripts/calibrate_eye_line.py`：在样本集上实测眼睑质心相对虹膜质心的 Δy/cropHeight，输出重标定后的 `EYE_LINE`。**先跑脚本拿到数，再改 `core/crop.py` 的常数**，并把样本量与实测 range 写进注释。
4. **切换锚点**（`core/detect.py` 眼睑质心）+ **应用新 EYE_LINE**（`core/crop.py`）。此步会改变所有照片的构图，必须目视确认纵向构图与改动前一致。
5. **新建 `core/metrics.py`** + 单测。先建立度量，才能量化后面的改善。
6. **接入旋正**：`core/geometry.py` 的旋正 + 越界检查接进 `ui/main_window.py` 与 `idphoto_cli.py`，加设置开关，重构告警。
7. **扩充回归集 + 验收**（见 §8）。
8. **新建 `scripts/debug_overlay.py`**。

---

## 8. Test Strategy

### 8.1 现有测试基建的两个坑（必须先修）

- `tests/test_detect.py:209` 只 `glob("*.jpg")`，**问题样片 `Question image.png` 不被任何测试覆盖** → 改为同时匹配 `*.png`。
- `samples/` 在 `.gitignore` 里，那个唯一跑真实照片的端到端测试**在 CI 上恒为 SKIP** → 需要几张可公开的合成/授权样片进仓，否则回归在 CI 上等于不存在。

### 8.2 单元测试（不依赖 samples/，CI 必跑）

| 测试 | 断言 |
|---|---|
| `rotation_matrix` 绕点旋转 | 该点是不动点；正交性；`invert_affine` 往返恒等 |
| `apply_affine` 保距 | 任意两点距离在旋转前后不变（这是 `face_height` 不受旋正影响的依据） |
| head pose 欧拉角分解 | 用构造好的已知矩阵验证 yaw/pitch/roll 与**符号约定** |
| `facial_axis_residual` | 完美对称的合成点集 → residual = 0；施加已知 roll → residual 按 sin 增长 |
| 越界检查 | 构造刚好越界 / 刚好不越界两种情形 |
| 旋正与水平定位解耦 | 对同一几何施加任意 roll，旋正后 `crop_center.x` 不变（容差 < 0.1% IOD） |
| `integer_crop_bounds` 宽高比 | 量化后的宽高比误差 < 现状 |

### 8.3 回归集（12 类，逐步补齐）

正脸+对称发型 / 不对称发型 / 轻微 roll / 轻微 yaw / 轻微 pitch / 戴眼镜 / 有刘海 / 长发 / 短发 / 天然不对称脸 / 大尺寸原图 / 低分辨率原图。

### 8.4 稳定性测试（自动化）

每张样片跑 8 变体：原图 / 0.75× / 0.5× / JPEG q90,q75,q60 / 亮度 ×0.9,×1.1。

**验收阈值**（取实测极差的约 2 倍，见 §3）：

| 指标 | 阈值 |
|---|---|
| 锚点 x 抖动 | ≤ 1.2% IOD |
| roll 估计抖动 | ≤ 1.5° |
| `crop_center` 抖动 | ≤ 1.0% cropWidth |
| 合成已知角度 θ 旋转后的 roll 还原 | ±0.5° 以内 |

### 8.5 核心验收指标

**`facial_axis_residual`：从现状的 1.05–5.48% IOD 降到 < 1.0% IOD。**

注意：`roll ≈ 0` 的样片本来就在 1.0–1.4%，旋正救不了它们 —— 那部分是真实的 yaw 与天然不对称，**不应该去动**。验收要按 roll 分档看：

- `|roll| > 1.0°` 的样片：**必须**收敛到 < 1.0% IOD
- `|roll| ≤ 1.0°` 的样片：**必须**基本不变（变化 < 0.3% IOD），任何"改善"都是过拟合信号

### 8.6 画质回归

旋正开启后成片的 Laplacian 方差需 ≥ 未旋正时的 95%（[E2] 实测 100.3%）。防止有人把 BICUBIC 改成 BILINEAR（实测掉到 80.7%）。

---

## 9. Manual Verification（必须真人做，AI 不得代为断言）

1. 用问题样片跑完整流程，目视确认下巴/人中/鼻尖的视觉轴落在照片中线上，且**脸没有被强行掰对称**。
2. 目视确认纵向构图（头顶留白、下巴位置）与改动前一致 —— 这是 EYE_LINE 重标定是否正确的唯一判据。
3. 关掉自动旋正开关，确认完全回到旧行为。
4. 拖动手动裁剪框，确认手感与改动前一致，无跳变、无累积漂移。
5. 用一张大 roll（>10°）且原图余量小的照片，确认走的是"跳过旋正 + 告警"分支而不是产生黑边。
6. **实际打印一张**确认成片可用（打印机纸张类型仍须选光泽照片纸，与本次改动无关）。

---

## 10. Rollback / Failure Handling

- 自动旋正是**带开关的增量**，关掉即回到旧几何路径（但锚点与 EYE_LINE 的改动是全局的，不受开关控制 —— 若锚点改动出问题需单独回滚步骤 4）。
- 越界时的降级路径明确：跳过旋正 + `insufficient_space` 告警，绝不产生黑边成片。
- 变换矩阵不可用时回退到外眼角两点估计 roll（注意符号约定相反）。
- 按 §7 分步提交，每步独立可 revert。

---

## 11. Out of Scope

- 不换人脸模型（[E2] 已证现有 478 点模型不是瓶颈；68/106 点方案在密度、iris、head pose、许可证、体积上全面劣于现状）。
- 不做 yaw/pitch 的几何矫正 —— 2D 仿射修不了三维姿态，只做检测与告警。
- 不动抠图、排版、导出、打印链路。
- 不动 `PLAN.md`，不移动既有 tag。
- 不把 debug overlay 接进主界面。

---

## 12. TODO / Unverified

- [ ] `EYE_LINE = 0.4235` 基于 n=5，**必须由步骤 3 的标定脚本在更大样本集上复算后定稿**。
- [ ] 戴眼镜 / 刘海遮挡样本下 16 点眼睑质心的稳定性 —— Not verified。
- [ ] 大 roll（>15°）样本的旋正表现 —— Not verified，当前只有 |roll| ≤ 4.09° 的实测。
- [ ] 低分辨率（<600px）原图的 landmark 稳定性 —— Not verified。
- [ ] `output_facial_transformation_matrixes=True` 对检测耗时的影响 —— Not verified，步骤 1 实测。
- [ ] CI 上没有真实样片，端到端回归目前恒 SKIP —— 需要可公开样片。

---

## 附录 A：诊断报告摘要

问题样片 `samples/Question image.png`（1122×1402）的完整几何：

```
eyeMidpoint(虹膜，现行锚点)  (586.14, 504.04)      eyeMidpoint(眼角)  (586.11, 508.79)
interOcularDistance          260.29 px(外眼角) / 183.78 px(虹膜)
noseTip #4    (581.63, 610.72)     mouthCenter (575.37, 716.19)
chin    #152  (568.21, 846.20)     forehead #10 (593.34, 338.97)
faceHeight 507.86     facialMidline: x = -0.05048·y + 611.41  (倾角 -2.89°)
yaw = -0.47°   pitch = +4.38°   roll = +2.72°(外眼角) / 2.94°(矩阵) / 2.89°(中线)
cropCenter = (586.14, 504.04)   cropWidth = 731.93   cropHeight = 1024.71
成片 25×35mm@300dpi = 295×413 px，缩放系数 0.4030
```

各点相对裁剪中线的偏差（反旋 2.72° 前 → 后）：

| 点 | 现状偏差 | 成片影响 | 反旋后 |
|---|---|---|---|
| forehead #10 | +7.20 px = +2.77% IOD | +2.90 px | −0.25% |
| eye midpoint | ±0.00（锚点，恒为 0） | 0 | ±0.00 |
| nose tip #4 | −4.50 px = −1.73% IOD | −1.82 px | +0.22% |
| mouth center | −9.01 px = −3.46% IOD | −3.63 px | +0.03% |
| **chin #152** | **−17.93 px = −6.89% IOD** | **−7.23 px = −0.612 mm** | **−0.64%** |

**额顶 (+2.77%) 与下巴 (−6.89%) 符号相反、量级随距眼线距离线性增长 —— 这是刚体旋转的特征签名。**
所以下巴的偏差不是"下巴偏了"，是"整张脸绕眼中点转了 2.72°"；用平移去补下巴，会在额头造成反向等量误差。这就是禁止 chin/nose compensation 的几何理由。

被排除的其他根因：
- **yaw**：问题样片 −0.47°，5 张全在 [−0.47°, +1.97°]。（它是 `8_290` 残差的来源，不是主症状的来源。）
- **pitch**：+4.38°，cos = 0.997，且 pitch 不产生水平位移。
- **landmark 误差**：抖动 0.23–0.53% IOD，比症状小一个数量级。
- **坐标变换错误**：全管线审计，EXIF 只做一次且在检测前，landmark 按全分辨率还原，crop box 全程在原图坐标系，只裁一次、只插值一次，唯一取整误差 ≤ 0.5 px。

---

## 附录 B：参考实现来源

- [Zeyi-Lin/HivisionIDPhotos](https://github.com/Zeyi-Lin/HivisionIDPhotos) — `hivision/creator/rotation_adjust.py`、`photo_adjuster.py`、`face_detector.py`、`__init__.py:164`
- [tsen-dev/face-cropper](https://github.com/tsen-dev/face-cropper) — `face_cropper.py`，MediaPipe FaceMesh + roll correction
- [dpar39/ppp](https://github.com/dpar39/ppp) — `libppp/src/PhotoPrintMaker.cpp`、`CrownChinEstimator.cpp`，ICAO 合规实现

三者均作为参考实现对待，不作为标准答案。本规划对它们的采纳与否决理由见 §5.1。
