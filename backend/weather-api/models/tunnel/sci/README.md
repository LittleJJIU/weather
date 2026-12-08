# 隧道增强权重

SCI 官方公开的三套增强权重，由项目原始下载目录复制，运行时不依赖该目录。

来源：https://github.com/vis-opt-group/SCI ，CVPR 2022。
许可证为随附的 MIT LICENSE。推理网络位于 `app/services/tunnel/sci.py`，仅保留照明估计与输入除法，不包含训练和自校准分支。

- easy.pt：b17326a26a93bf187ecbab217f9d3c57467a8b56020d4d9ff600ba257bbffb36
- medium.pt：4ff1e7e66e8f18114f790e5085ca4c936f0858e329e7ad1cb65b8aa09a9c6916
- difficult.pt：657fa1f280cae1035df0d5cbe628e91f2d0f28660df608a3fa3f7e9a71da5a13

这三套权重来自不同难度训练集，不能简单理解成单一亮度参数的三个档位。没有额外色调变换、降噪或传统增强。
