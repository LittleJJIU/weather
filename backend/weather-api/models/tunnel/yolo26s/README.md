# 隧道人员防护检测权重

- 文件：`best.pt`，YOLO26s，自定义三类检测。
- 类别：`0 person`（人员）、`1 Safety helmet`（安全帽）、`2 Reflective Vest`（反光衣）。
- 训练输入尺寸：640；运行时输入为未经 SCI 增强的原始帧。
- 来源：本项目隧道检测训练完成后提供的最佳权重。已复制至此，运行时不读取训练目录、训练数据或训练脚本。
- SHA-256：`2d36bd65ee3936aa5cc4b8518e5b60c71a53472a02659e9cf8d51488b22b5930`。

通过 `app/services/tunnel/detector.py` 延迟加载，使用现有 Ultralytics 和 PyTorch。状态查询只检查本地权重是否存在，不加载模型或下载文件。首次启动检测时加载模型并校验类别。

可选环境参数：`TUNNEL_YOLO_DEVICE=auto`（自动选择 CUDA / CPU，亦可指定 `cpu` 或 `0`），`TUNNEL_YOLO_CONFIDENCE=0.25`（接口未传阈值时的默认值）。修改环境参数后重启 Weather 后端。网页“接入配置 → 检测设置”的置信度按请求优先使用，实时生效，无需重新加载模型。
