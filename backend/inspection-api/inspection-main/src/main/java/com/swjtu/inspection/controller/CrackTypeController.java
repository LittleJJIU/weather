package com.swjtu.inspection.controller;

import com.swjtu.inspection.common.enums.MessageEnum;
import com.swjtu.inspection.common.vo.ResultVO;
import com.swjtu.inspection.po.CrackType;
import com.swjtu.inspection.service.CrackTypeService;
import io.swagger.annotations.Api;
import io.swagger.annotations.ApiOperation;
import io.swagger.annotations.ApiResponse;
import io.swagger.annotations.ApiResponses;
import lombok.extern.slf4j.Slf4j;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

import javax.annotation.Resource;
import java.util.List;

@RestController
@RequestMapping("api")
@Slf4j
@Api(tags = "裂缝类型获取")
public class CrackTypeController {

    @Resource
    CrackTypeService crackTypeService;

    @GetMapping("getAll")
    @ApiOperation(value = "获取裂缝类型")
    @ApiResponses({
            @ApiResponse(code = 200, message = "ok")
    })
    public ResultVO getAll() {
        try {
            List<CrackType> types = crackTypeService.getCrackType();
            return ResultVO.success(MessageEnum.MSG_OK, types);
        } catch (Exception e) {
            e.printStackTrace();
            return ResultVO.error(e.getMessage());
        }
    }

}
