# Nvidia B300

[docs.nvidia.com/reference-architectures/hgx-ai-factory/components](https://docs.nvidia.com/reference-architectures/hgx-ai-factory/components)

# DX690

HGX B300 的 GPU 在单机内部通过 NVLink 互联；多台服务器之间通常通过 InfiniBand 或高速以太网通信，具体取决于采购和网络配置。


nvidia-smi	# GPU 型号、数量和显存
nvidia-smi topo -m # **当前节点内** GPU 之间的拓扑



# Slurm

Slurm 根据可用资源、队列及策略分配机器，并启动作业。
