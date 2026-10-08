package com.swjtu.inspection.vo;

import io.swagger.annotations.ApiModel;
import io.swagger.annotations.ApiModelProperty;
import lombok.*;

@Data
@NoArgsConstructor
@AllArgsConstructor
@ApiModel(value = "用户信息", description = "巡检系统用户信息")
@ToString
@Builder
public class UserVo {
    private Long id;

    private String username;

    private String password;

    //权限等级
    @ApiModelProperty(value = "权限等级")
    private Integer grade;

    //账号状态 1启用 2禁用
    @ApiModelProperty(value = "账号状态 1启用 2禁用")
    private Integer status;
}
