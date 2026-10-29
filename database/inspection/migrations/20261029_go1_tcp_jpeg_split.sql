-- Split example_tcpJpegStreamBoth (top=video0, bottom=video1) onto left/right previews.
-- One TCP port; Weather crops top -> left camera, bottom -> right camera.
UPDATE robot_camera
 SET source_type='tcp-jpeg',
     source_config=JSON_OBJECT('host','127.0.0.1','port',5611,'crop','top'),
     enabled=TRUE,
     unavailable_reason=NULL,
     name='left camera',
     updated_at=CURRENT_TIMESTAMP(3)
 WHERE id='go1-left';
UPDATE robot_camera
 SET source_type='tcp-jpeg',
     source_config=JSON_OBJECT('host','127.0.0.1','port',5611,'crop','bottom'),
     enabled=TRUE,
     unavailable_reason=NULL,
     name='right camera',
     updated_at=CURRENT_TIMESTAMP(3)
 WHERE id='go1-right';
UPDATE robot_camera
 SET enabled=FALSE,
     unavailable_reason='split to left/right cameras',
     updated_at=CURRENT_TIMESTAMP(3)
 WHERE id='go1-front';
