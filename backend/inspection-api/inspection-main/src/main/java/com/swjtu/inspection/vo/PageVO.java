package com.swjtu.inspection.vo;

import lombok.AllArgsConstructor;
import lombok.Builder;
import lombok.Data;
import lombok.NoArgsConstructor;


@Data
@AllArgsConstructor
@NoArgsConstructor
@Builder
public class PageVO<T> {
    Long total;
    Long size;
    Long current;
    Long pages;
    T records;
}
