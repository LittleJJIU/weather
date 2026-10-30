package com.swjtu.inspection.po;

import com.baomidou.mybatisplus.annotation.TableName;
import com.baomidou.mybatisplus.annotation.TableId;
import java.time.LocalDateTime;
import com.baomidou.mybatisplus.annotation.TableField;
import java.io.Serializable;
import com.baomidou.mybatisplus.annotation.*;
import io.swagger.annotations.ApiModel;
import io.swagger.annotations.ApiModelProperty;
import lombok.*;

/**
 * <p>
 *
 * </p>
 *
 * @author zhangjie
 *
 */
@Data
@Builder
@AllArgsConstructor
@NoArgsConstructor
@EqualsAndHashCode(callSuper = false)
@TableName("alarm")
@ApiModel(value = "Alarm对象", description = "")
public class Alarm implements Serializable {

    private static final long serialVersionUID = 1L;

    @TableId(value = "id", type = IdType.AUTO)
    private Integer id;

    @TableField("type_code")
    private String typeCode;

    @TableField("min_width")
    private Double minWidth;

    @TableField("max_width")
    private Double maxWidth;

    @TableField("avg_width_px")
    private Double avgWidthPx;

    @TableField("location_desc")
    private String locationDesc;

    @TableField("distance_m")
    private Double distanceM;

    @TableField("pic_src")
    private String picSrc;

    @TableField("handle")
    private Integer handle;

    @TableField("create_time")
    private LocalDateTime createTime;


}
