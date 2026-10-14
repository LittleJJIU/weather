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
        when(service.addAlarm(anyString(), anyDouble(), anyString(), anyString(), anyInt(),
                nullable(Double.class), nullable(Double.class))).thenReturn(true);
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
        verify(service).addAlarm("危险裂缝", 23.5, filename, "12", 0, 2.0, 40.0);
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
        when(service.addAlarm(anyString(), anyDouble(), anyString(), anyString(), anyInt(),
                nullable(Double.class), nullable(Double.class))).thenReturn(false);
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
        verify(service, times(2)).addAlarm(eq("普通裂缝"), eq(9.5), anyString(), eq(""), eq(0), eq(2.0), eq(9.5));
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
        verify(service, times(2)).addAlarm(eq("普通裂缝"), eq(5.0), anyString(), eq(""), eq(0), isNull(), isNull());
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
}
