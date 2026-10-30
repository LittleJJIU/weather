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
import java.io.DataInputStream;
import java.io.InputStream;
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
    public ResultVO getAll(String startTime, String endTime, Integer handle, String type, Integer page, Integer size,
                          @RequestParam(defaultValue = "false") boolean cracksOnly) {
        try {
            PageVO pageVO = crackAlarmService.getAlarm(startTime, endTime, handle, type, page, size, cracksOnly);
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

    @PostMapping(value = "/save_segmented_image", produces = "text/plain;charset=UTF-8")
    @ApiOperation(value = "保存图片，添加告警")
    @ApiResponses({
            @ApiResponse(code = 200, message = "ok")
    })
    public String saveSegmentedImage(
            @RequestParam("file") MultipartFile file,
            @RequestParam("size") double size,   // 文件大小
            @RequestParam("position") String position, // 裂缝位置信息
            @RequestParam("type") String type,
            @RequestParam(value = "min_width", required = false) Double minWidth,
            @RequestParam(value = "max_width", required = false) Double maxWidth
    ) {
        return saveAlarmImage(file, size, position, type, minWidth, maxWidth);
    }

    @PostMapping(value = "/saveBatchSegmentedImage", produces = "text/plain;charset=UTF-8")
    @ApiOperation(value = "展示没用")
    @ApiResponses({
            @ApiResponse(code = 200, message = "ok")
    })
    public String saveBatchSegmentedImage(
            @RequestParam("file") MultipartFile file,
            @RequestParam("size") double size,   // 文件大小
            @RequestParam("position") String position, // 裂缝位置信息
            @RequestParam("type") String type,
            @RequestParam(value = "min_width", required = false) Double minWidth,
            @RequestParam(value = "max_width", required = false) Double maxWidth
    ) {
        return saveAlarmImage(file, size, position, type, minWidth, maxWidth);
    }

    private boolean validWidthRange(Double minWidth, Double maxWidth, double size) {
        if (minWidth == null && maxWidth == null) return true; // Legacy upload clients.
        return minWidth != null && maxWidth != null
                && Double.isFinite(minWidth) && Double.isFinite(maxWidth) && Double.isFinite(size)
                && minWidth > 0 && minWidth <= maxWidth && minWidth <= size && size <= maxWidth;
    }

    private String saveAlarmImage(MultipartFile file, double size, String position, String type,
                                  Double minWidth, Double maxWidth) {
        if (!validWidthRange(minWidth, maxWidth, size)) {
            return "文件保存失败：最小和最大宽度无效";
        }
        Path destination = null;
        try {
            Path directory = Paths.get(uploadDir).toAbsolutePath().normalize();
            Files.createDirectories(directory);
            String originalName = file.getOriginalFilename() == null
                    ? "segmented_image.png"
                    : Paths.get(file.getOriginalFilename()).getFileName().toString();
            String fileName = UUID.randomUUID() + "_" + originalName;
            destination = directory.resolve(fileName).normalize();
            if (!destination.startsWith(directory)) {
                throw new IOException("非法文件名");
            }
            try (InputStream input = file.getInputStream()) {
                Files.copy(input, destination, StandardCopyOption.REPLACE_EXISTING);
            }
            if (!crackAlarmService.addAlarm(type, size, fileName, position, 0, minWidth, maxWidth)) {
                throw new IOException("告警写入失败");
            }
            return "文件已保存: " + fileName + " | 裂缝宽度: " + size + " | 位置: " + position;
        } catch (IOException | RuntimeException e) {
            if (destination != null) {
                try {
                    Files.deleteIfExists(destination);
                } catch (IOException cleanupError) {
                    log.error("清理未同步的图片失败", cleanupError);
                }
            }
            log.error("保存裂缝分割图片失败", e);
            return "文件保存失败";
        }
    }

    @PostMapping("/save_segmented_video")
    @ApiOperation(value = "保存分割视频，按平均裂缝宽度添加告警")
    public ResultVO saveSegmentedVideo(
            @RequestParam("file") MultipartFile file,
            @RequestParam("size") double size,
            @RequestParam(value = "position", defaultValue = "") String position,
            @RequestParam("type") String type,
            @RequestParam(value = "min_width", required = false) Double minWidth,
            @RequestParam(value = "max_width", required = false) Double maxWidth
    ) {
        if (!Double.isFinite(size) || size <= 0
                || !("普通裂缝".equals(type) || "危险裂缝".equals(type))) {
            return ResultVO.error("需要有效的平均裂缝宽度和告警类型");
        }
        if (!validWidthRange(minWidth, maxWidth, size)) {
            return ResultVO.error("最小和最大宽度无效");
        }
        if (file.isEmpty() || file.getSize() > 200L * 1024 * 1024) {
            return ResultVO.error("结果视频不能为空且不能超过 200MB");
        }
        if (position.length() > 64) {
            return ResultVO.error("巡检位置过长");
        }
        // Persist a server-generated .mp4 path so retrieval has the right MIME
        // type while sharing media retrieval with existing image records.
        try (DataInputStream input = new DataInputStream(file.getInputStream())) {
            byte[] header = new byte[12];
            input.readFully(header);
            if (header[4] != 'f' || header[5] != 't' || header[6] != 'y' || header[7] != 'p') {
                return ResultVO.error("结果文件必须为 MP4 视频");
            }
        } catch (IOException e) {
            return ResultVO.error("无法读取 MP4 视频");
        }
        Path destination = null;
        try {
            Path directory = Paths.get(uploadDir).toAbsolutePath().normalize();
            Files.createDirectories(directory);
            String fileName = UUID.randomUUID() + ".mp4";
            destination = directory.resolve(fileName);
            try (InputStream input = file.getInputStream()) {
                Files.copy(input, destination);
            }
            if (!crackAlarmService.addAlarm(type, size, fileName, position, 0, minWidth, maxWidth)) {
                throw new IOException("告警写入失败");
            }
            return ResultVO.success(MessageEnum.MSG_OK, fileName);
        } catch (IOException | RuntimeException e) {
            if (destination != null) {
                try {
                    Files.deleteIfExists(destination);
                } catch (IOException cleanupError) {
                    log.error("清理未同步的视频失败", cleanupError);
                }
            }
            log.error("保存裂缝分割视频失败", e);
            return ResultVO.error("视频告警保存失败，请重试");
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
