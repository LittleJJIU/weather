package com.swjtu.inspection.common.enums;

/**
 * Response codes used by the current inspection APIs.
 */
public enum MessageEnum {
    NOT_PERMISSION(403, "无权限!"),
    EM3_QUERY_ERROR(3002, "查询失败!"),
    EM4_USER_ALREADY_REG(4001, "该用户已经注册!"),
    EM4_NO_THIS_USER(4002, "没有此用户!"),
    EM4_USER_PWD_ERROR(4007, "用户名或密码不对!"),
    MSG_ERR(500, "Err"),
    MSG_OK(200, "OK");

    private final Integer resCode;
    private final String resMsg;

    MessageEnum(int resCode, String resMsg) {
        this.resCode = resCode;
        this.resMsg = resMsg;
    }

    public String getResMsg() {
        return resMsg;
    }

    public Integer getResCode() {
        return resCode;
    }
}
