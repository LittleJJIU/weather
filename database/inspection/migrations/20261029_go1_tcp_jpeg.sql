-- Additive only. Enables Go1 TCP JPEG preview on the unused front-camera seed.
-- Does not overwrite cameras that were already customized or enabled.
UPDATE robot_camera
 SET source_type='tcp-jpeg',
     source_config='{"host":"127.0.0.1","port":5611,"crop":"full"}',
     enabled=TRUE,
     unavailable_reason=NULL,
     name='前方相机 · TCP JPEG',
     updated_at=CURRENT_TIMESTAMP(3)
 WHERE id='go1-front'
   AND source_type='udp-bridge'
   AND enabled=FALSE;
