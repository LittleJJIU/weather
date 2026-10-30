-- Keep one eye of each stereo row so left/right previews are a single image.
UPDATE robot_camera
 SET source_config=JSON_OBJECT('host','127.0.0.1','port',5611,'crop','top-left'),
     updated_at=CURRENT_TIMESTAMP(3)
 WHERE id='go1-left';
UPDATE robot_camera
 SET source_config=JSON_OBJECT('host','127.0.0.1','port',5611,'crop','bottom-left'),
     updated_at=CURRENT_TIMESTAMP(3)
 WHERE id='go1-right';
