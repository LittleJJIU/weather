package com.swjtu.inspection.common.vo;

import com.swjtu.inspection.common.enums.MessageEnum;
import lombok.AllArgsConstructor;
import lombok.Data;
import lombok.NoArgsConstructor;


/**
 * 公共的返回对象
 */
@Data
@AllArgsConstructor
@NoArgsConstructor
public class ResultVO<T> {
    private Integer code;
    private String message;
    private T data;



    /**
     * 成功返回对象
     * @param messageEnum
     * @return
     */

    public static ResultVO success(MessageEnum messageEnum){
        return new ResultVO(messageEnum.getResCode(), messageEnum.getResMsg(),null);
    }


    /**
     * 成功返回对象
     * @param messageEnum
     * @param data
     * @return
     */
    public static <T>ResultVO<T> success(MessageEnum messageEnum,T data){
        return new ResultVO(messageEnum.getResCode(),messageEnum.getResMsg(),data);
    }

    /**
     * 失败返回对象
     * @param messageEnum
     * @return
     */
    public static ResultVO error(MessageEnum messageEnum){
        return new ResultVO(messageEnum.getResCode(), messageEnum.getResMsg(), null);
    }
    public static ResultVO error(String error){
        return new ResultVO(400, error, null);
    }

    /**
     * 失败返回对象
     * @param messageEnum
     * @param data
     * @return
     */
    public static <T>ResultVO<T> error(MessageEnum messageEnum,T data){
        return new ResultVO(messageEnum.getResCode(),messageEnum.getResMsg(),data);
    }

}
