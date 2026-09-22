cityscapes_crop_size = (
    1024,
    1024,
)
cityscapes_root = 'data/cityscapes/'
cityscapes_test_pipeline = [
    dict(type='LoadImageFromFile'),
    dict(keep_ratio=True, scale=(
        2048,
        1024,
    ), type='Resize'),
    dict(type='LoadAnnotations'),
    dict(type='PackSegInputs'),
]
cityscapes_train_pipeline = [
    dict(type='LoadImageFromFile'),
    dict(type='LoadAnnotations'),
    dict(scale=(
        2048,
        1024,
    ), type='Resize'),
    dict(cat_max_ratio=0.75, crop_size=(
        1024,
        1024,
    ), type='RandomCrop'),
    dict(prob=0.5, type='RandomFlip'),
    dict(type='PhotoMetricDistortion'),
    dict(type='PackSegInputs'),
]
cityscapes_type = 'CityscapesDataset'
crop_size = (
    1024,
    1024,
)
default_hooks = dict(
    checkpoint=dict(
        by_epoch=False, interval=4000, max_keep_ckpts=3,
        type='CheckpointHook'),
    logger=dict(interval=50, log_metric_by_epoch=False, type='LoggerHook'),
    param_scheduler=dict(type='ParamSchedulerHook'),
    sampler_seed=dict(type='DistSamplerSeedHook'),
    timer=dict(type='IterTimerHook'),
    visualization=dict(type='SegVisualizationHook'))
default_scope = 'mmseg'
embed_multi = dict(decay_mult=0.0, lr_mult=1.0)
env_cfg = dict(
    cudnn_benchmark=True,
    dist_cfg=dict(backend='nccl'),
    mp_cfg=dict(mp_start_method='fork', opencv_num_threads=0))
find_unused_parameters = True
fog_acdc_crop_size = (
    1024,
    1024,
)
fog_acdc_root = 'data/acdc/'
fog_acdc_test_pipeline = [
    dict(type='LoadImageFromFile'),
    dict(keep_ratio=True, scale=(
        1920,
        1080,
    ), type='Resize'),
    dict(type='LoadAnnotations'),
    dict(type='PackSegInputs'),
]
fog_acdc_train_pipeline = [
    dict(type='LoadImageFromFile'),
    dict(type='LoadAnnotations'),
    dict(
        max_size=2048,
        resize_type='ResizeShortestEdge',
        scales=[
            540,
            648,
            756,
            864,
            972,
            1080,
            1188,
            1296,
            1404,
            1512,
            1620,
            1728,
            1836,
            1944,
            2052,
            2160,
        ],
        type='RandomChoiceResize'),
    dict(cat_max_ratio=0.75, crop_size=(
        1024,
        1024,
    ), type='RandomCrop'),
    dict(prob=0.5, type='RandomFlip'),
    dict(type='PhotoMetricDistortion'),
    dict(type='PackSegInputs'),
]
fog_acdc_type = 'CityscapesDataset'
launcher = 'pytorch'
load_from = None
log_level = 'INFO'
log_processor = dict(by_epoch=False)
model = dict(
    backbone=dict(
        block_chunks=0,
        depth=24,
        embed_dim=1024,
        ffn_bias=True,
        ffn_layer='mlp',
        img_size=1024,
        init_cfg=dict(
            checkpoint='checkpoints/dinov2_converted_1024x1024.pth',
            type='Pretrained'),
        init_values=1e-05,
        mlp_ratio=4,
        num_heads=16,
        patch_size=16,
        proj_bias=True,
        qkv_bias=True,
        reins_config=dict(
            embed_dims=1024,
            link_token_to_query=True,
            lora_dim=16,
            num_layers=24,
            patch_size=16,
            token_length=100,
            type='LoRAReins'),
        type='ReinsDinoVisionTransformer'),
    data_preprocessor=dict(
        bgr_to_rgb=True,
        mean=[
            123.675,
            116.28,
            103.53,
        ],
        pad_val=0,
        seg_pad_val=255,
        size=(
            1024,
            1024,
        ),
        std=[
            58.395,
            57.12,
            57.375,
        ],
        type='SegDataPreProcessor'),
    decode_head=dict(
        align_corners=False,
        enforce_decoder_input_project=False,
        feat_channels=256,
        in_channels=[
            1024,
            1024,
            1024,
            1024,
        ],
        loss_cls=dict(
            class_weight=[
                1.0,
                1.0,
                1.0,
                1.0,
                1.0,
                1.0,
                1.0,
                1.0,
                1.0,
                1.0,
                1.0,
                1.0,
                1.0,
                1.0,
                1.0,
                1.0,
                1.0,
                1.0,
                1.0,
                0.1,
            ],
            loss_weight=2.0,
            reduction='mean',
            type='mmdet.CrossEntropyLoss',
            use_sigmoid=False),
        loss_dice=dict(
            activate=True,
            eps=1.0,
            loss_weight=5.0,
            naive_dice=True,
            reduction='mean',
            type='mmdet.DiceLoss',
            use_sigmoid=True),
        loss_mask=dict(
            loss_weight=5.0,
            reduction='mean',
            type='mmdet.CrossEntropyLoss',
            use_sigmoid=True),
        num_classes=19,
        num_queries=100,
        num_transformer_feat_level=3,
        out_channels=256,
        pixel_decoder=dict(
            act_cfg=dict(type='ReLU'),
            encoder=dict(
                init_cfg=None,
                layer_cfg=dict(
                    ffn_cfg=dict(
                        act_cfg=dict(inplace=True, type='ReLU'),
                        embed_dims=256,
                        feedforward_channels=1024,
                        ffn_drop=0.0,
                        num_fcs=2),
                    self_attn_cfg=dict(
                        batch_first=True,
                        dropout=0.0,
                        embed_dims=256,
                        im2col_step=64,
                        init_cfg=None,
                        norm_cfg=None,
                        num_heads=8,
                        num_levels=3,
                        num_points=4)),
                num_layers=6),
            init_cfg=None,
            norm_cfg=dict(num_groups=32, type='GN'),
            num_outs=3,
            positional_encoding=dict(normalize=True, num_feats=128),
            type='mmdet.MSDeformAttnPixelDecoder'),
        positional_encoding=dict(normalize=True, num_feats=128),
        replace_query_feat=True,
        strides=[
            4,
            8,
            16,
            32,
        ],
        train_cfg=dict(
            assigner=dict(
                match_costs=[
                    dict(type='mmdet.ClassificationCost', weight=2.0),
                    dict(
                        type='mmdet.CrossEntropyLossCost',
                        use_sigmoid=True,
                        weight=5.0),
                    dict(
                        eps=1.0,
                        pred_act=True,
                        type='mmdet.DiceCost',
                        weight=5.0),
                ],
                type='mmdet.HungarianAssigner'),
            importance_sample_ratio=0.75,
            num_points=12544,
            oversample_ratio=3.0,
            sampler=dict(type='mmdet.MaskPseudoSampler')),
        transformer_decoder=dict(
            init_cfg=None,
            layer_cfg=dict(
                cross_attn_cfg=dict(
                    attn_drop=0.0,
                    batch_first=True,
                    dropout_layer=None,
                    embed_dims=256,
                    num_heads=8,
                    proj_drop=0.0),
                ffn_cfg=dict(
                    act_cfg=dict(inplace=True, type='ReLU'),
                    add_identity=True,
                    dropout_layer=None,
                    embed_dims=256,
                    feedforward_channels=2048,
                    ffn_drop=0.0,
                    num_fcs=2),
                self_attn_cfg=dict(
                    attn_drop=0.0,
                    batch_first=True,
                    dropout_layer=None,
                    embed_dims=256,
                    num_heads=8,
                    proj_drop=0.0)),
            num_layers=9,
            return_intermediate=True),
        type='ReinMask2FormerHead'),
    test_cfg=dict(crop_size=(
        1024,
        1024,
    ), mode='slide', stride=(
        683,
        683,
    )),
    train_cfg=dict(),
    type='EncoderDecoder')
night_acdc_crop_size = (
    1024,
    1024,
)
night_acdc_root = 'data/acdc/'
night_acdc_test_pipeline = [
    dict(type='LoadImageFromFile'),
    dict(keep_ratio=True, scale=(
        1920,
        1080,
    ), type='Resize'),
    dict(type='LoadAnnotations'),
    dict(type='PackSegInputs'),
]
night_acdc_train_pipeline = [
    dict(type='LoadImageFromFile'),
    dict(type='LoadAnnotations'),
    dict(
        max_size=2048,
        resize_type='ResizeShortestEdge',
        scales=[
            540,
            648,
            756,
            864,
            972,
            1080,
            1188,
            1296,
            1404,
            1512,
            1620,
            1728,
            1836,
            1944,
            2052,
            2160,
        ],
        type='RandomChoiceResize'),
    dict(cat_max_ratio=0.75, crop_size=(
        1024,
        1024,
    ), type='RandomCrop'),
    dict(prob=0.5, type='RandomFlip'),
    dict(type='PhotoMetricDistortion'),
    dict(type='PackSegInputs'),
]
night_acdc_type = 'CityscapesDataset'
num_classes = 19
optim_wrapper = dict(
    constructor='PEFTOptimWrapperConstructor',
    optimizer=dict(
        betas=(
            0.9,
            0.999,
        ),
        eps=1e-08,
        lr=6e-05,
        type='AdamW',
        weight_decay=0.05),
    paramwise_cfg=dict(
        custom_keys=dict({
            'learnable_tokens': dict(decay_mult=0.0, lr_mult=1.0),
            'level_embed': dict(decay_mult=0.0, lr_mult=1.0),
            'norm': dict(decay_mult=0.0),
            'query_embed': dict(decay_mult=0.0, lr_mult=1.0),
            'reins.scale': dict(decay_mult=0.0, lr_mult=1.0)
        }),
        norm_decay_mult=0.0))
param_scheduler = [
    dict(
        begin=0,
        by_epoch=False,
        end=10000,
        start_factor=1e-06,
        type='LinearLR'),
    dict(
        begin=10000,
        by_epoch=False,
        end=40000,
        eta_min=0.0,
        power=0.9,
        type='PolyLR'),
]
rain_acdc_crop_size = (
    1024,
    1024,
)
rain_acdc_root = 'data/acdc/'
rain_acdc_test_pipeline = [
    dict(type='LoadImageFromFile'),
    dict(keep_ratio=True, scale=(
        1920,
        1080,
    ), type='Resize'),
    dict(type='LoadAnnotations'),
    dict(type='PackSegInputs'),
]
rain_acdc_train_pipeline = [
    dict(type='LoadImageFromFile'),
    dict(type='LoadAnnotations'),
    dict(
        max_size=2048,
        resize_type='ResizeShortestEdge',
        scales=[
            540,
            648,
            756,
            864,
            972,
            1080,
            1188,
            1296,
            1404,
            1512,
            1620,
            1728,
            1836,
            1944,
            2052,
            2160,
        ],
        type='RandomChoiceResize'),
    dict(cat_max_ratio=0.75, crop_size=(
        1024,
        1024,
    ), type='RandomCrop'),
    dict(prob=0.5, type='RandomFlip'),
    dict(type='PhotoMetricDistortion'),
    dict(type='PackSegInputs'),
]
rain_acdc_type = 'CityscapesDataset'
randomness = dict(seed=42)
resume = False
snow_acdc_crop_size = (
    1024,
    1024,
)
snow_acdc_root = 'data/acdc/'
snow_acdc_test_pipeline = [
    dict(type='LoadImageFromFile'),
    dict(keep_ratio=True, scale=(
        1920,
        1080,
    ), type='Resize'),
    dict(type='LoadAnnotations'),
    dict(type='PackSegInputs'),
]
snow_acdc_train_pipeline = [
    dict(type='LoadImageFromFile'),
    dict(type='LoadAnnotations'),
    dict(
        max_size=2048,
        resize_type='ResizeShortestEdge',
        scales=[
            540,
            648,
            756,
            864,
            972,
            1080,
            1188,
            1296,
            1404,
            1512,
            1620,
            1728,
            1836,
            1944,
            2052,
            2160,
        ],
        type='RandomChoiceResize'),
    dict(cat_max_ratio=0.75, crop_size=(
        1024,
        1024,
    ), type='RandomCrop'),
    dict(prob=0.5, type='RandomFlip'),
    dict(type='PhotoMetricDistortion'),
    dict(type='PackSegInputs'),
]
snow_acdc_type = 'CityscapesDataset'
test_cfg = dict(type='TestLoop')
test_dataloader = dict(
    batch_size=1,
    dataset=dict(
        data_prefix=dict(
            img_path='leftImg8bit/val', seg_map_path='gtFine/val'),
        data_root='data/cityscapes/',
        pipeline=[
            dict(type='LoadImageFromFile'),
            dict(keep_ratio=True, scale=(
                2048,
                1024,
            ), type='Resize'),
            dict(type='LoadAnnotations'),
            dict(type='PackSegInputs'),
        ],
        type='CityscapesDataset'),
    num_workers=4,
    persistent_workers=True,
    sampler=dict(shuffle=False, type='DefaultSampler'))
test_evaluator = dict(
    iou_metrics=[
        'mIoU',
    ], type='IoUMetric')
train_cfg = dict(
    max_iters=40000, type='IterBasedTrainLoop', val_interval=10000)
train_cityscapes = dict(
    data_prefix=dict(
        img_path='leftImg8bit/train', seg_map_path='gtFine/train'),
    data_root='data/cityscapes/',
    pipeline=[
        dict(type='LoadImageFromFile'),
        dict(type='LoadAnnotations'),
        dict(scale=(
            2048,
            1024,
        ), type='Resize'),
        dict(cat_max_ratio=0.75, crop_size=(
            1024,
            1024,
        ), type='RandomCrop'),
        dict(prob=0.5, type='RandomFlip'),
        dict(type='PhotoMetricDistortion'),
        dict(type='PackSegInputs'),
    ],
    type='CityscapesDataset')
train_dataloader = dict(
    batch_size=2,
    dataset=dict(
        data_prefix=dict(
            img_path='leftImg8bit/train', seg_map_path='gtFine/train'),
        data_root='data/cityscapes/',
        pipeline=[
            dict(type='LoadImageFromFile'),
            dict(type='LoadAnnotations'),
            dict(
                max_size=4096,
                resize_type='ResizeShortestEdge',
                scales=[
                    512,
                    614,
                    716,
                    819,
                    921,
                    1024,
                    1126,
                    1228,
                    1331,
                    1433,
                    1536,
                    1638,
                    1740,
                    1843,
                    1945,
                    2048,
                ],
                type='RandomChoiceResize'),
            dict(
                cat_max_ratio=0.75,
                crop_size=(
                    1024,
                    1024,
                ),
                type='RandomCrop'),
            dict(prob=0.5, type='RandomFlip'),
            dict(type='PhotoMetricDistortion'),
            dict(type='PackSegInputs'),
        ],
        type='CityscapesDataset'),
    num_workers=2,
    persistent_workers=True,
    pin_memory=True,
    sampler=dict(shuffle=True, type='InfiniteSampler'))
train_fog_acdc = dict(
    data_prefix=dict(
        img_path='rgb_anon/fog/train', seg_map_path='gt/fog/train'),
    data_root='data/acdc/',
    img_suffix='_rgb_anon.png',
    pipeline=[
        dict(type='LoadImageFromFile'),
        dict(type='LoadAnnotations'),
        dict(
            max_size=2048,
            resize_type='ResizeShortestEdge',
            scales=[
                540,
                648,
                756,
                864,
                972,
                1080,
                1188,
                1296,
                1404,
                1512,
                1620,
                1728,
                1836,
                1944,
                2052,
                2160,
            ],
            type='RandomChoiceResize'),
        dict(cat_max_ratio=0.75, crop_size=(
            1024,
            1024,
        ), type='RandomCrop'),
        dict(prob=0.5, type='RandomFlip'),
        dict(type='PhotoMetricDistortion'),
        dict(type='PackSegInputs'),
    ],
    seg_map_suffix='_gt_labelTrainIds.png',
    type='CityscapesDataset')
train_night_acdc = dict(
    data_prefix=dict(
        img_path='rgb_anon/night/train', seg_map_path='gt/night/train'),
    data_root='data/acdc/',
    img_suffix='_rgb_anon.png',
    pipeline=[
        dict(type='LoadImageFromFile'),
        dict(type='LoadAnnotations'),
        dict(
            max_size=2048,
            resize_type='ResizeShortestEdge',
            scales=[
                540,
                648,
                756,
                864,
                972,
                1080,
                1188,
                1296,
                1404,
                1512,
                1620,
                1728,
                1836,
                1944,
                2052,
                2160,
            ],
            type='RandomChoiceResize'),
        dict(cat_max_ratio=0.75, crop_size=(
            1024,
            1024,
        ), type='RandomCrop'),
        dict(prob=0.5, type='RandomFlip'),
        dict(type='PhotoMetricDistortion'),
        dict(type='PackSegInputs'),
    ],
    seg_map_suffix='_gt_labelTrainIds.png',
    type='CityscapesDataset')
train_pipeline = [
    dict(type='LoadImageFromFile'),
    dict(type='LoadAnnotations'),
    dict(
        max_size=4096,
        resize_type='ResizeShortestEdge',
        scales=[
            512,
            614,
            716,
            819,
            921,
            1024,
            1126,
            1228,
            1331,
            1433,
            1536,
            1638,
            1740,
            1843,
            1945,
            2048,
        ],
        type='RandomChoiceResize'),
    dict(cat_max_ratio=0.75, crop_size=(
        1024,
        1024,
    ), type='RandomCrop'),
    dict(prob=0.5, type='RandomFlip'),
    dict(type='PhotoMetricDistortion'),
    dict(type='PackSegInputs'),
]
train_rain_acdc = dict(
    data_prefix=dict(
        img_path='rgb_anon/rain/train', seg_map_path='gt/rain/train'),
    data_root='data/acdc/',
    img_suffix='_rgb_anon.png',
    pipeline=[
        dict(type='LoadImageFromFile'),
        dict(type='LoadAnnotations'),
        dict(
            max_size=2048,
            resize_type='ResizeShortestEdge',
            scales=[
                540,
                648,
                756,
                864,
                972,
                1080,
                1188,
                1296,
                1404,
                1512,
                1620,
                1728,
                1836,
                1944,
                2052,
                2160,
            ],
            type='RandomChoiceResize'),
        dict(cat_max_ratio=0.75, crop_size=(
            1024,
            1024,
        ), type='RandomCrop'),
        dict(prob=0.5, type='RandomFlip'),
        dict(type='PhotoMetricDistortion'),
        dict(type='PackSegInputs'),
    ],
    seg_map_suffix='_gt_labelTrainIds.png',
    type='CityscapesDataset')
train_snow_acdc = dict(
    data_prefix=dict(
        img_path='rgb_anon/snow/train', seg_map_path='gt/snow/train'),
    data_root='data/acdc/',
    img_suffix='_rgb_anon.png',
    pipeline=[
        dict(type='LoadImageFromFile'),
        dict(type='LoadAnnotations'),
        dict(
            max_size=2048,
            resize_type='ResizeShortestEdge',
            scales=[
                540,
                648,
                756,
                864,
                972,
                1080,
                1188,
                1296,
                1404,
                1512,
                1620,
                1728,
                1836,
                1944,
                2052,
                2160,
            ],
            type='RandomChoiceResize'),
        dict(cat_max_ratio=0.75, crop_size=(
            1024,
            1024,
        ), type='RandomCrop'),
        dict(prob=0.5, type='RandomFlip'),
        dict(type='PhotoMetricDistortion'),
        dict(type='PackSegInputs'),
    ],
    seg_map_suffix='_gt_labelTrainIds.png',
    type='CityscapesDataset')
tta_model = dict(type='SegTTAModel')
val_cfg = dict(type='ValLoop')
val_cityscapes = dict(
    data_prefix=dict(img_path='leftImg8bit/val', seg_map_path='gtFine/val'),
    data_root='data/cityscapes/',
    pipeline=[
        dict(type='LoadImageFromFile'),
        dict(keep_ratio=True, scale=(
            2048,
            1024,
        ), type='Resize'),
        dict(type='LoadAnnotations'),
        dict(type='PackSegInputs'),
    ],
    type='CityscapesDataset')
val_dataloader = dict(
    batch_size=1,
    dataset=dict(
        datasets=[
            dict(
                data_prefix=dict(
                    img_path='rgb_anon/night/val',
                    seg_map_path='gt/night/val'),
                data_root='data/acdc/',
                img_suffix='_rgb_anon.png',
                pipeline=[
                    dict(type='LoadImageFromFile'),
                    dict(keep_ratio=True, scale=(
                        1920,
                        1080,
                    ), type='Resize'),
                    dict(type='LoadAnnotations'),
                    dict(type='PackSegInputs'),
                ],
                seg_map_suffix='_gt_labelTrainIds.png',
                type='CityscapesDataset'),
            dict(
                data_prefix=dict(
                    img_path='rgb_anon/snow/val', seg_map_path='gt/snow/val'),
                data_root='data/acdc/',
                img_suffix='_rgb_anon.png',
                pipeline=[
                    dict(type='LoadImageFromFile'),
                    dict(keep_ratio=True, scale=(
                        1920,
                        1080,
                    ), type='Resize'),
                    dict(type='LoadAnnotations'),
                    dict(type='PackSegInputs'),
                ],
                seg_map_suffix='_gt_labelTrainIds.png',
                type='CityscapesDataset'),
            dict(
                data_prefix=dict(
                    img_path='rgb_anon/fog/val', seg_map_path='gt/fog/val'),
                data_root='data/acdc/',
                img_suffix='_rgb_anon.png',
                pipeline=[
                    dict(type='LoadImageFromFile'),
                    dict(keep_ratio=True, scale=(
                        1920,
                        1080,
                    ), type='Resize'),
                    dict(type='LoadAnnotations'),
                    dict(type='PackSegInputs'),
                ],
                seg_map_suffix='_gt_labelTrainIds.png',
                type='CityscapesDataset'),
            dict(
                data_prefix=dict(
                    img_path='rgb_anon/rain/val', seg_map_path='gt/rain/val'),
                data_root='data/acdc/',
                img_suffix='_rgb_anon.png',
                pipeline=[
                    dict(type='LoadImageFromFile'),
                    dict(keep_ratio=True, scale=(
                        1920,
                        1080,
                    ), type='Resize'),
                    dict(type='LoadAnnotations'),
                    dict(type='PackSegInputs'),
                ],
                seg_map_suffix='_gt_labelTrainIds.png',
                type='CityscapesDataset'),
            dict(
                data_prefix=dict(
                    img_path='leftImg8bit/val', seg_map_path='gtFine/val'),
                data_root='data/cityscapes/',
                pipeline=[
                    dict(type='LoadImageFromFile'),
                    dict(keep_ratio=True, scale=(
                        2048,
                        1024,
                    ), type='Resize'),
                    dict(type='LoadAnnotations'),
                    dict(type='PackSegInputs'),
                ],
                type='CityscapesDataset'),
        ],
        type='ConcatDataset'),
    num_workers=4,
    persistent_workers=True,
    sampler=dict(shuffle=False, type='DefaultSampler'))
val_evaluator = dict(
    dataset_keys=[
        'night/',
        'cityscapes/',
        'fog/',
        'snow/',
        'rain/',
    ],
    iou_metrics=[
        'mIoU',
    ],
    mean_used_keys=[
        'night/',
        'fog/',
        'snow/',
        'rain/',
    ],
    type='DGIoUMetric')
val_fog_acdc = dict(
    data_prefix=dict(img_path='rgb_anon/fog/val', seg_map_path='gt/fog/val'),
    data_root='data/acdc/',
    img_suffix='_rgb_anon.png',
    pipeline=[
        dict(type='LoadImageFromFile'),
        dict(keep_ratio=True, scale=(
            1920,
            1080,
        ), type='Resize'),
        dict(type='LoadAnnotations'),
        dict(type='PackSegInputs'),
    ],
    seg_map_suffix='_gt_labelTrainIds.png',
    type='CityscapesDataset')
val_night_acdc = dict(
    data_prefix=dict(
        img_path='rgb_anon/night/val', seg_map_path='gt/night/val'),
    data_root='data/acdc/',
    img_suffix='_rgb_anon.png',
    pipeline=[
        dict(type='LoadImageFromFile'),
        dict(keep_ratio=True, scale=(
            1920,
            1080,
        ), type='Resize'),
        dict(type='LoadAnnotations'),
        dict(type='PackSegInputs'),
    ],
    seg_map_suffix='_gt_labelTrainIds.png',
    type='CityscapesDataset')
val_rain_acdc = dict(
    data_prefix=dict(img_path='rgb_anon/rain/val', seg_map_path='gt/rain/val'),
    data_root='data/acdc/',
    img_suffix='_rgb_anon.png',
    pipeline=[
        dict(type='LoadImageFromFile'),
        dict(keep_ratio=True, scale=(
            1920,
            1080,
        ), type='Resize'),
        dict(type='LoadAnnotations'),
        dict(type='PackSegInputs'),
    ],
    seg_map_suffix='_gt_labelTrainIds.png',
    type='CityscapesDataset')
val_snow_acdc = dict(
    data_prefix=dict(img_path='rgb_anon/snow/val', seg_map_path='gt/snow/val'),
    data_root='data/acdc/',
    img_suffix='_rgb_anon.png',
    pipeline=[
        dict(type='LoadImageFromFile'),
        dict(keep_ratio=True, scale=(
            1920,
            1080,
        ), type='Resize'),
        dict(type='LoadAnnotations'),
        dict(type='PackSegInputs'),
    ],
    seg_map_suffix='_gt_labelTrainIds.png',
    type='CityscapesDataset')
vis_backends = [
    dict(type='LocalVisBackend'),
    dict(type='TensorboardVisBackend'),
]
visualizer = dict(
    name='visualizer',
    type='SegLocalVisualizer',
    vis_backends=[
        dict(type='LocalVisBackend'),
        dict(type='TensorboardVisBackend'),
    ])
work_dir = '/home/wzx/release/Rein/work_dirs/dinov2_citys2acdc/rein_dinov2_mask2former_1024x1024_bs4x2'
