package com.swjtu.inspection.controller;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.swjtu.inspection.service.CrackAlarmService;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;
import org.springframework.mock.web.MockMultipartFile;
import org.springframework.test.util.ReflectionTestUtils;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.setup.MockMvcBuilders;

import java.nio.file.Files;
import java.nio.file.Path;
import java.util.stream.Stream;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.ArgumentMatchers.*;
import static org.mockito.Mockito.*;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.multipart;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.*;
import static org.hamcrest.Matchers.containsString;

class VideoAlarmTest {
    @TempDir Path uploads;
    CrackAlarmService service;
    MockMvc mvc;
    byte[] mp4Header = {0, 0, 0, 24, 'f', 't', 'y', 'p', 'i', 's', 'o', 'm'};

    @BeforeEach void setup() {
        service = mock(CrackAlarmService.class);
        when(service.addAlarm(anyString(), anyString(), anyInt(),
                nullable(Double.class), nullable(Double.class), nullable(Double.class), nullable(String.class), nullable(Double.class))).thenReturn(true);
        CrackAlarmController controller = new CrackAlarmController();
        ReflectionTestUtils.setField(controller, "crackAlarmService", service);
        ReflectionTestUtils.setField(controller, "uploadDir", uploads.toString());
        mvc = MockMvcBuilders.standaloneSetup(controller).build();
    }

    @Test void persistsVideoWithAverageWidthAndPendingAlarm() throws Exception {
        String response = mvc.perform(multipart("/api/save_segmented_video")
                .file(new MockMultipartFile("file", "../../source.mp4", "video/mp4", mp4Header))
                .param("size", "23.5").param("type", "危险裂缝").param("position", "12")
                .param("min_width", "2").param("max_width", "40"))
                .andExpect(status().isOk()).andExpect(jsonPath("$.code").value(200))
                .andReturn().getResponse().getContentAsString();
        String filename = new ObjectMapper().readTree(response).get("data").asText();
        assertTrue(filename.matches("[a-f0-9-]+\\.mp4"));
        assertArrayEquals(mp4Header, Files.readAllBytes(uploads.resolve(filename)));
        verify(service).addAlarm("危险裂缝", filename, 0, 2.0, 40.0, 23.5, "12", null);
    }

    @Test void rejectsMissingOrInvalidCrackMeasurements() throws Exception {
        for (String width : new String[]{"0", "-1", "NaN", "Infinity"}) {
            mvc.perform(multipart("/api/save_segmented_video")
                    .file(new MockMultipartFile("file", "sample.mp4", "video/mp4", mp4Header))
                    .param("size", width).param("type", "普通裂缝"))
                    .andExpect(jsonPath("$.code").value(400));
        }
        mvc.perform(multipart("/api/save_segmented_video")
                .file(new MockMultipartFile("file", "sample.mp4", "video/mp4", mp4Header))
                .param("size", "5").param("type", "无裂缝"))
                .andExpect(jsonPath("$.code").value(400));
        verifyNoInteractions(service);
    }

    @Test void rejectsNonMp4InsteadOfCreatingBrokenAlarm() throws Exception {
        mvc.perform(multipart("/api/save_segmented_video")
                .file(new MockMultipartFile("file", "fake.mp4", "video/mp4", new byte[24]))
                .param("size", "5").param("type", "普通裂缝"))
                .andExpect(jsonPath("$.code").value(400));
        verifyNoInteractions(service);
    }

    @Test void removesVideoWhenAlarmInsertFails() throws Exception {
        when(service.addAlarm(anyString(), anyString(), anyInt(),
                nullable(Double.class), nullable(Double.class), nullable(Double.class), nullable(String.class), nullable(Double.class))).thenReturn(false);
        mvc.perform(multipart("/api/save_segmented_video")
                .file(new MockMultipartFile("file", "sample.mp4", "video/mp4", mp4Header))
                .param("size", "5").param("type", "普通裂缝"))
                .andExpect(jsonPath("$.code").value(400));
        try (Stream<Path> files = Files.list(uploads)) {
            assertEquals(0, files.count());
        }
    }

    @Test void persistsImageAndBatchImageWidthRanges() throws Exception {
        for (String endpoint : new String[]{"save_segmented_image", "saveBatchSegmentedImage"}) {
            mvc.perform(multipart("/api/" + endpoint)
                    .file(new MockMultipartFile("file", "sample.png", "image/png", new byte[24]))
                    .param("size", "9.5").param("type", "普通裂缝").param("position", "")
                    .param("min_width", "2").param("max_width", "9.5"))
                    .andExpect(status().isOk()).andExpect(content().string(containsString("文件已保存")));
        }
        verify(service, times(2)).addAlarm(eq("普通裂缝"), anyString(), eq(0), eq(2.0), eq(9.5), isNull(), isNull(), isNull());
    }

    @Test void oldClientsMayOmitWidthRanges() throws Exception {
        mvc.perform(multipart("/api/save_segmented_video")
                .file(new MockMultipartFile("file", "sample.mp4", "video/mp4", mp4Header))
                .param("size", "5").param("type", "普通裂缝"))
                .andExpect(jsonPath("$.code").value(200));
        mvc.perform(multipart("/api/save_segmented_image")
                .file(new MockMultipartFile("file", "sample.png", "image/png", new byte[24]))
                .param("size", "5").param("type", "普通裂缝").param("position", ""))
                .andExpect(content().string(containsString("文件已保存")));
        verify(service).addAlarm(eq("普通裂缝"), anyString(), eq(0), isNull(), isNull(), eq(5.0), isNull(), isNull());
        verify(service).addAlarm(eq("普通裂缝"), anyString(), eq(0), isNull(), eq(5.0), isNull(), isNull(), isNull());
    }

    @Test void rejectsNonfiniteReversedOrIncompleteRangesBeforeSaving() throws Exception {
        String[][] ranges = {{"-1", "8"}, {"NaN", "8"}, {"2", "Infinity"}, {"9", "8"},
                {"2", null}, {null, "8"}, {"6", "8"}, {"2", "4"}};
        for (String endpoint : new String[]{"save_segmented_image", "save_segmented_video"}) {
            for (String[] range : ranges) {
                org.springframework.test.web.servlet.request.MockHttpServletRequestBuilder request =
                        multipart("/api/" + endpoint)
                        .file(new MockMultipartFile("file", "sample.mp4", "video/mp4", mp4Header))
                        .param("size", "5").param("type", "普通裂缝").param("position", "");
                if (range[0] != null) request.param("min_width", range[0]);
                if (range[1] != null) request.param("max_width", range[1]);
                if (endpoint.endsWith("video")) {
                    mvc.perform(request).andExpect(jsonPath("$.code").value(400));
                } else {
                    mvc.perform(request).andExpect(content().string(containsString("失败")));
                }
            }
        }
        verifyNoInteractions(service);
        try (Stream<Path> files = Files.list(uploads)) {
            assertEquals(0, files.count());
        }
    }
    @Test void acceptsExplicitVideoAverageAndTextLocationWithoutInferringDistance() throws Exception {
        mvc.perform(multipart("/api/save_segmented_video")
                .file(new MockMultipartFile("file", "sample.mp4", "video/mp4", mp4Header))
                .param("size", "2.5").param("average_width", "2.5").param("type", "DANGER")
                .param("min_width", "0.8").param("max_width", "4.6")
                .param("location_desc", "巡检点B-桥面中央").param("distance_m", "12.5"))
                .andExpect(jsonPath("$.code").value(200));
        verify(service).addAlarm(eq("DANGER"), anyString(), eq(0),
                eq(0.8), eq(4.6), eq(2.5), eq("巡检点B-桥面中央"), eq(12.5));
    }
    @Test void rejectsInvalidExplicitMetadataBeforeWritingFilesOrAlarm() throws Exception {
        mvc.perform(multipart("/api/save_segmented_video")
                .file(new MockMultipartFile("file", "sample.mp4", "video/mp4", mp4Header))
                .param("size", "2.5").param("average_width", "3.2").param("type", "DANGER"))
                .andExpect(jsonPath("$.code").value(400));
        mvc.perform(multipart("/api/save_segmented_image")
                .file(new MockMultipartFile("file", "sample.png", "image/png", new byte[24]))
                .param("size", "3.2").param("type", "NORMAL").param("distance_m", "-1"))
                .andExpect(content().string(containsString("失败")));
        verifyNoInteractions(service);
    }

    @Test void newUploadsWorkWithoutSizeAndPositionParameters() throws Exception {
        mvc.perform(multipart("/api/save_segmented_image")
                .file(new MockMultipartFile("file", "sample.png", "image/png", new byte[24]))
                .param("type", "NORMAL").param("min_width", "0.8").param("max_width", "3.2")
                .param("location_desc", "巡检点B-桥面中央"))
                .andExpect(content().string(containsString("文件已保存")));
        verify(service).addAlarm(eq("NORMAL"), anyString(), eq(0), eq(0.8), eq(3.2), isNull(), eq("巡检点B-桥面中央"), isNull());
        mvc.perform(multipart("/api/save_segmented_video")
                .file(new MockMultipartFile("file", "sample.mp4", "video/mp4", mp4Header))
                .param("type", "DANGER").param("average_width", "2.5")
                .param("min_width", "0.8").param("max_width", "4.6").param("distance_m", "12.5"))
                .andExpect(jsonPath("$.code").value(200));
        verify(service).addAlarm(eq("DANGER"), anyString(), eq(0), eq(0.8), eq(4.6), eq(2.5), isNull(), eq(12.5));
    }

}
