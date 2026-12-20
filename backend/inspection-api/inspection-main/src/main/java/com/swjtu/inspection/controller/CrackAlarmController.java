package com.swjtu.inspection.controller;

import com.swjtu.inspection.common.enums.MessageEnum;
import com.swjtu.inspection.common.vo.ResultVO;
import com.swjtu.inspection.service.CrackAlarmService;
import com.swjtu.inspection.domain.AlarmType;
import com.swjtu.inspection.domain.AlarmMetadata;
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
import java.util.Map;
import java.util.HashMap;
import com.swjtu.inspection.config.security.AlarmAuthConfig;
import org.springframework.http.HttpStatus;
import org.springframework.web.server.ResponseStatusException;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;

@RestController
@RequestMapping("api")
@Slf4j
@Api(tags = "裂缝告警获取")
public class CrackAlarmController {

    @Resource
    CrackAlarmService crackAlarmService;

    @Resource
    AlarmAuthConfig alarmAuth;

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
    @ApiOperation(value = "添加告警，使用明确宽度和位置字段")
    public ResultVO addAlarm(String typeCode, String picSrc, Integer handle, Double minWidth, Double maxWidth,
                             Double avgWidthPx, String locationDesc, Double distanceM) {
        try {
            boolean saved = crackAlarmService.addAlarm(typeCode, picSrc, handle, minWidth, maxWidth,
                    avgWidthPx, locationDesc, distanceM);
            return saved ? ResultVO.success(MessageEnum.MSG_OK, true) : ResultVO.error("告警写入失败");
        } catch (IllegalArgumentException error) {
            return ResultVO.error(error.getMessage());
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

    @PostMapping(value = "/agent/alarms/image", produces = "text/plain;charset=UTF-8")
    public String saveAgentImage(@RequestHeader("Authorization") String authorization,
                                 @RequestHeader("X-Alarm-Grant") String grant,
                                 @RequestParam("file") MultipartFile file,
                                 @RequestParam("resultId") String resultId,
                                 @RequestParam("clientRequestId") String requestId,
                                 @RequestParam("type") String type,
                                 @RequestParam("min_width") Double minimum,
                                 @RequestParam("max_width") Double maximum) throws IOException, NoSuchAlgorithmException {
        Map<String, Object> payload = new HashMap<>();
        payload.put("resultId", resultId);
        payload.put("clientRequestId", requestId);
        payload.put("type", type);
        payload.put("min_width", minimum);
        payload.put("max_width", maximum);
        MessageDigest digest = MessageDigest.getInstance("SHA-256");
        try (InputStream input = file.getInputStream()) {
            byte[] buffer = new byte[8192];
            int size;
            while ((size = input.read(buffer)) != -1) digest.update(buffer, 0, size);
        }
        StringBuilder hex = new StringBuilder();
        for (byte part : digest.digest()) hex.append(String.format("%02x", part));
        payload.put("sha256", hex.toString());
        if (!alarmAuth.consumeGrant(authorization, grant, payload)) {
            throw new ResponseStatusException(HttpStatus.FORBIDDEN);
        }
        return saveAlarmImage(file, null, null, type, minimum, maximum, null, null);
    }

    @PostMapping(value = "/save_segmented_image", produces = "text/plain;charset=UTF-8")
    @ApiOperation(value = "保存图片，添加告警")
    @ApiResponses({
            @ApiResponse(code = 200, message = "ok")
    })
    public String saveSegmentedImage(
            @RequestParam("file") MultipartFile file,
            @RequestParam(value = "size", required = false) Double legacySize,   // 图片最大裂缝宽度，px（旧兼容参数）
            @RequestParam(value = "position", required = false) String legacyPosition, // 裂缝位置信息
            @RequestParam("type") String type,
            @RequestParam(value = "min_width", required = false) Double minWidth,
            @RequestParam(value = "max_width", required = false) Double maxWidth,
            @RequestParam(value = "location_desc", required = false) String locationDesc,
            @RequestParam(value = "distance_m", required = false) Double distanceM
    ) {
        return saveAlarmImage(file, legacySize, legacyPosition, type, minWidth, maxWidth, locationDesc, distanceM);
    }

    @PostMapping(value = "/saveBatchSegmentedImage", produces = "text/plain;charset=UTF-8")
    @ApiOperation(value = "展示没用")
    @ApiResponses({
            @ApiResponse(code = 200, message = "ok")
    })
    public String saveBatchSegmentedImage(
            @RequestParam("file") MultipartFile file,
            @RequestParam(value = "size", required = false) Double legacySize,   // 图片最大裂缝宽度，px（旧兼容参数）
            @RequestParam(value = "position", required = false) String legacyPosition, // 裂缝位置信息
            @RequestParam("type") String type,
            @RequestParam(value = "min_width", required = false) Double minWidth,
            @RequestParam(value = "max_width", required = false) Double maxWidth,
            @RequestParam(value = "location_desc", required = false) String locationDesc,
            @RequestParam(value = "distance_m", required = false) Double distanceM
    ) {
        return saveAlarmImage(file, legacySize, legacyPosition, type, minWidth, maxWidth, locationDesc, distanceM);
    }

    private double explicitWidth(Double value, Double legacySize) {
        if (value != null && legacySize != null && Double.compare(value, legacySize) != 0)
            throw new IllegalArgumentException("宽度参数冲突");
        Double width = value == null ? legacySize : value;
        if (width == null || !Double.isFinite(width) || width <= 0)
            throw new IllegalArgumentException("需要明确的正数宽度（px）");
        return width;
    }

    private boolean validWidthRange(Double minWidth, Double maxWidth, double size) {
        if (minWidth == null && maxWidth == null) return true; // Legacy upload clients.
        return minWidth != null && maxWidth != null
                && Double.isFinite(minWidth) && Double.isFinite(maxWidth) && Double.isFinite(size)
                && minWidth > 0 && minWidth <= maxWidth && minWidth <= size && size <= maxWidth;
    }

    private String saveAlarmImage(MultipartFile file, Double legacySize, String legacyPosition, String type,
                                  Double minWidth, Double maxWidth, String locationDesc, Double distanceM) {
        Path destination = null;
        try {
            double maximum = explicitWidth(maxWidth, legacySize);
            locationDesc = AlarmMetadata.location(locationDesc, legacyPosition);
            if (!validWidthRange(minWidth, maxWidth, maximum) || AlarmType.from(type) == AlarmType.NONE)
                throw new IllegalArgumentException("裂缝类型或最小/最大宽度无效");
            AlarmMetadata.validate(locationDesc, distanceM, minWidth, maximum);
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
            if (!crackAlarmService.addAlarm(type, fileName, 0, minWidth, maximum, null, locationDesc, distanceM)) {
                throw new IOException("告警写入失败");
            }
            return "文件已保存: " + fileName;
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
            @RequestParam(value = "size", required = false) Double legacySize,
            @RequestParam(value = "position", required = false) String legacyPosition,
            @RequestParam("type") String type,
            @RequestParam(value = "min_width", required = false) Double minWidth,
            @RequestParam(value = "max_width", required = false) Double maxWidth,
            @RequestParam(value = "location_desc", required = false) String locationDesc,
            @RequestParam(value = "distance_m", required = false) Double distanceM,
            @RequestParam(value = "average_width", required = false) Double averageWidth
    ) {
        final double average;
        try {
            average = explicitWidth(averageWidth, legacySize);
            locationDesc = AlarmMetadata.location(locationDesc, legacyPosition);
            if (AlarmType.from(type) == AlarmType.NONE || !validWidthRange(minWidth, maxWidth, average))
                throw new IllegalArgumentException("无效的裂缝类型或宽度范围");
            AlarmMetadata.validate(locationDesc, distanceM, average, minWidth, maxWidth);
        } catch (IllegalArgumentException error) {
            return ResultVO.error("无效的裂缝类型、宽度或位置");
        }
        if (file.isEmpty() || file.getSize() > 200L * 1024 * 1024) {
            return ResultVO.error("结果视频不能为空且不能超过 200MB");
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
            if (!crackAlarmService.addAlarm(type, fileName, 0, minWidth, maxWidth,
                    average, locationDesc, distanceM)) {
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
