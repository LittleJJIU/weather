# This file is self-contained so the inference service does not depend on the
# training machine's local_configs/_base_ directory.
_base_ = []

import os

# OMI30K contains 256x256 PNG image/mask pairs. Some masks contain
# antialiased grayscale pixels, so both the training pipeline and the
# evaluation GT loader binarize them with the dataset's documented threshold.
dataset_type = 'CustomDataset'
data_root = os.environ.get('SEGMAN_DATA_ROOT', './datasets/omi30k_file')
classes = ('background', 'crack')
palette = [[0, 0, 0], [255, 0, 0]]
binary_threshold = 128

img_norm_cfg = dict(
    mean=[123.675, 116.28, 103.53],
    std=[58.395, 57.12, 57.375],
    to_rgb=True)
crop_size = (256, 256)

train_pipeline = [
    dict(type='LoadImageFromFile'),
    dict(type='LoadAnnotations', binary_threshold=binary_threshold),
    dict(
        type='Resize',
        img_scale=crop_size,
        ratio_range=(0.75, 1.25),
        keep_ratio=True),
    dict(type='RandomCrop', crop_size=crop_size, cat_max_ratio=1.0),
    dict(type='RandomFlip', prob=0.5),
    dict(type='PhotoMetricDistortion'),
    dict(type='Normalize', **img_norm_cfg),
    dict(type='Pad', size=crop_size, pad_val=0, seg_pad_val=255),
    dict(type='DefaultFormatBundle'),
    dict(type='Collect', keys=['img', 'gt_semantic_seg']),
]

test_pipeline = [
    dict(type='LoadImageFromFile'),
    dict(
        type='MultiScaleFlipAug',
        img_scale=crop_size,
        flip=False,
        transforms=[
            dict(type='Resize', keep_ratio=True),
            dict(type='RandomFlip'),
            dict(type='Normalize', **img_norm_cfg),
            dict(type='ImageToTensor', keys=['img']),
            dict(type='Collect', keys=['img']),
        ]),
]

common_dataset = dict(
    type=dataset_type,
    data_root=data_root,
    img_suffix='.png',
    seg_map_suffix='.png',
    classes=classes,
    palette=palette,
    ignore_index=255,
    reduce_zero_label=False,
    gt_seg_map_loader_cfg=dict(binary_threshold=binary_threshold))

data = dict(
    # With 4 GPUs this gives a total batch size of 32.
    samples_per_gpu=8,
    workers_per_gpu=4,
    train=dict(
        **common_dataset,
        img_dir='train_img',
        ann_dir='train_lab',
        pipeline=train_pipeline),
    val=dict(
        **common_dataset,
        img_dir='val_img',
        ann_dir='val_lab',
        pipeline=test_pipeline),
    test=dict(
        **common_dataset,
        img_dir='test_img',
        ann_dir='test_lab',
        pipeline=test_pipeline))

norm_cfg = dict(type='SyncBN', requires_grad=True)
model = dict(
    type='EncoderDecoder',
    pretrained=None,
    backbone=dict(
        type='SegMANEncoder_s',
        # The service loads the complete fine-tuned checkpoint below, so an
        # ImageNet pretraining checkpoint is neither needed nor portable.
        pretrained=None,
        style='pytorch'),
    decode_head=dict(
        type='SegMANDecoder',
        in_channels=[64, 144, 288, 512],
        in_index=[0, 1, 2, 3],
        channels=144,
        feat_proj_dim=288,
        dropout_ratio=0.1,
        num_classes=2,
        norm_cfg=norm_cfg,
        align_corners=False,
        loss_decode=[
            dict(
                type='CrossEntropyLoss',
                use_sigmoid=False,
                class_weight=[1.0, 5.0],
                avg_non_ignore=True,
                loss_weight=1.0,
                loss_name='loss_ce'),
            dict(
                type='DiceLoss',
                loss_weight=1.0,
                loss_name='loss_dice'),
        ]),
    train_cfg=dict(),
    test_cfg=dict(mode='whole'))

# The original SegMAN learning rate is scaled from batch 16 to batch 32.
optimizer = dict(
    _delete_=True,
    type='AdamW',
    lr=1.2e-4,
    betas=(0.9, 0.999),
    weight_decay=0.01,
    paramwise_cfg=dict(
        custom_keys={
            'pos_block': dict(decay_mult=0.),
            'norm': dict(decay_mult=0.),
            'head': dict(lr_mult=10.),
        }))
# Keep training in FP32. The selective-scan/SyncBN path can occasionally
# produce non-finite BN statistics under legacy MMCV FP16 training. Gradient
# clipping provides an additional guard against rare unstable batches.
optimizer_config = dict(
    _delete_=True, grad_clip=dict(max_norm=1.0, norm_type=2))
lr_config = dict(
    _delete_=True,
    policy='poly',
    warmup='linear',
    warmup_iters=1000,
    warmup_ratio=1e-6,
    power=1.0,
    min_lr=0.0,
    by_epoch=False)

runner = dict(type='IterBasedRunner', max_iters=40000)
checkpoint_config = dict(by_epoch=False, interval=2000, max_keep_ckpts=5)
evaluation = dict(
    interval=2000,
    metric=['mIoU', 'mDice', 'mFscore'],
    pre_eval=True,
    save_best='IoU.crack',
    rule='greater')

work_dir = os.environ.get('SEGMAN_WORK_DIR', './work_dirs/segman_s_omi30k')
