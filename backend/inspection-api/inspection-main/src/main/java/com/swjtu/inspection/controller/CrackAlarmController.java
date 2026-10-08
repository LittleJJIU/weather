package com.swjtu.inspection.controller;

import com.swjtu.inspection.common.enums.MessageEnum;
import com.swjtu.inspection.common.vo.ResultVO;
import com.swjtu.inspection.service.CrackAlarmService;
import com.swjtu.inspection.vo.CrackNumVo;
import com.swjtu.inspection.vo.PageVO;
import io.swagger.annotations.Api;
import io.swagger.annotations.ApiOperation;
import io.swagger.annotations.ApiResponse;
import io.swagger.annotations.ApiResponses;
import lombok.extern.slf4j.Slf4j;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.web.bind.annotation.*;
import org.springframework.web.multipart.MultipartFile;

import javax.annotation.Resource;
import java.io.IOException;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.Paths;
import java.nio.file.StandardCopyOption;
import java.util.List;
import java.util.UUID;

@RestController
@RequestMapping("api")
@Slf4j
@Api(tags = "裂缝告警获取")
public class CrackAlarmController {

    @Resource
    CrackAlarmService crackAlarmService;

    @Value("${app.upload-dir:./data/uploads}")
    private String uploadDir;


    @GetMapping("getAlarms")
    @ApiOperation(value = "获取裂缝类型")
    @ApiResponses({
            @ApiResponse(code = 200, message = "ok")
    })
    public ResultVO getAll(String startTime, String endTime, Integer handle, String type, Integer page, Integer size) {
        try {
            PageVO pageVO = crackAlarmService.getAlarm(startTime, endTime, handle, type, page, size);
            return ResultVO.success(MessageEnum.MSG_OK, pageVO);
        } catch (Exception e) {
            e.printStackTrace();
            return ResultVO.error(e.getMessage());
        }

    }

    @GetMapping("addAlarm")
    @ApiOperation(value = "添加告警")
    @ApiResponses({
            @ApiResponse(code = 200, message = "ok")
    })
    public ResultVO addAlarm(String typeCode, Double size, String picSrc, String position, Integer handle) {
        try {
            boolean res = crackAlarmService.addAlarm(typeCode, size, picSrc, position, handle);
            return ResultVO.success(MessageEnum.MSG_OK, true);
        } catch (Exception e) {
            e.printStackTrace();
            return ResultVO.error(e.getMessage());
        }
    }

    @PutMapping("alarms/{id}/handle")
    @ApiOperation(value = "更新裂缝告警处理状态")
    public ResultVO updateAlarmHandle(@PathVariable Integer id, @RequestParam Integer handle) {
        if (handle == null || (handle != 0 && handle != 1 && handle != 2)) {
            return ResultVO.error("无效的处理状态");
        }
        boolean updated = crackAlarmService.updateAlarmHandle(id, handle);
        return updated
                ? ResultVO.success(MessageEnum.MSG_OK, true)
                : ResultVO.error("告警不存在");
    }

    @PostMapping("/save_segmented_image")
    @ApiOperation(value = "保存图片，添加告警")
    @ApiResponses({
            @ApiResponse(code = 200, message = "ok")
    })
    public String saveSegmentedImage(
            @RequestParam("file") MultipartFile file,
            @RequestParam("size") double size,   // 文件大小
            @RequestParam("position") String position, // 裂缝位置信息
            @RequestParam("type") String type
    ) {
        return saveAlarmImage(file, size, position, type);
    }

    @PostMapping("/saveBatchSegmentedImage")
    @ApiOperation(value = "展示没用")
    @ApiResponses({
            @ApiResponse(code = 200, message = "ok")
    })
    public String saveBatchSegmentedImage(
            @RequestParam("file") MultipartFile file,
            @RequestParam("size") double size,   // 文件大小
            @RequestParam("position") String position, // 裂缝位置信息
            @RequestParam("type") String type
    ) {
        return saveAlarmImage(file, size, position, type);
    }

    private String saveAlarmImage(MultipartFile file, double size, String position, String type) {
        try {
            Path directory = Paths.get(uploadDir).toAbsolutePath().normalize();
            Files.createDirectories(directory);
            String originalName = file.getOriginalFilename() == null
                    ? "segmented_image.png"
                    : Paths.get(file.getOriginalFilename()).getFileName().toString();
            String fileName = UUID.randomUUID() + "_" + originalName;
            Path destination = directory.resolve(fileName).normalize();
            if (!destination.startsWith(directory)) {
                throw new IOException("非法文件名");
            }
            Files.copy(file.getInputStream(), destination, StandardCopyOption.REPLACE_EXISTING);
            crackAlarmService.addAlarm(type, size, fileName, position, 0);
            return "文件已保存: " + fileName + " | 裂缝宽度: " + size + " | 位置: " + position;
        } catch (IOException e) {
            log.error("保存裂缝分割图片失败", e);
            return "文件保存失败";
        }
    }

    @GetMapping("/getCountDetails")
    @ApiOperation(value = "获取数量统计")
    @ApiResponses({
            @ApiResponse(code = 200, message = "ok")
    })
    public ResultVO getCountDetails() {
        try {
            List<CrackNumVo> countDetails = crackAlarmService.getCountDetails();
            return ResultVO.success(MessageEnum.MSG_OK, countDetails);
        } catch (Exception e) {
            return ResultVO.error(e.toString());
        }

    }

    @GetMapping("/getCrackTrend")
    @ApiOperation(value = "获取裂缝趋势")
    @ApiResponses({
            @ApiResponse(code = 200, message = "ok")
    })
    public ResultVO getCrackTrend() {
        try {
            List<Integer> countDetails = crackAlarmService.getCrackTrend();
            return ResultVO.success(MessageEnum.MSG_OK, countDetails);
        } catch (Exception e) {
            return ResultVO.error(e.toString());
        }

    }

    @GetMapping("/getCenterCrackNum")
    @ApiOperation(value = "获取首页中间部分裂缝数据")
    @ApiResponses({
            @ApiResponse(code = 200, message = "ok")
    })
    public ResultVO getCenterCrackNum() {
        try {
            List<Integer> countDetails = crackAlarmService.getCenterCrackNum();
            return ResultVO.success(MessageEnum.MSG_OK, countDetails);
        } catch (Exception e) {
            return ResultVO.error(e.toString());
        }

    }
}
