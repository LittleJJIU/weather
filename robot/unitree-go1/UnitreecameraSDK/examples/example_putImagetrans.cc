#include <opencv2/opencv.hpp>
#include <iostream>
#include <unistd.h>
#include <UnitreeCameraSDK.hpp>
int main(int argc, char *argv[])
{
    // UnitreeCamera cam0("trans_rect_config_cam1.yaml"); ///< init camera by device node number
    UnitreeCamera cam1("trans_rect_config_cam2.yaml"); ///< init camera by device node number
    // if(!cam0.isOpened())   ///< get camera open state
    //     exit(EXIT_FAILURE);   
    if(!cam1.isOpened())   ///< get camera open state
        exit(EXIT_FAILURE);        
    // cam0.startCapture(true,false); ///< disable share memory sharing and able image h264 encoding
    cam1.startCapture(true,false); ///< disable share memory sharing and able image h264 encoding

    usleep(500000);
    while(cam1.isOpened())
    {
        cv::Mat left0,right0, left1, right1;
        // if(!cam0.getRectStereoFrame(left0,right0))
        // {
        //     usleep(500);
        //     continue;
        // }
         if(!cam1.getRectStereoFrame(left1,right1))
        {
            usleep(500);
            continue;
        }
        char key = cv::waitKey(10);
        if(key == 27) // press ESC key
           break;
    }
    
    // cam0.stopCapture(); ///< stop camera capturing
    cam1.stopCapture(); ///< stop camera capturing
    return 0;
}

