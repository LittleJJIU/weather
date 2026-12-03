"""Keep frame polling out of access-log noise, while retaining all failures."""
import logging


class TunnelFrameAccessFilter(logging.Filter):
    def filter(self, record):
        values=record.args
        if isinstance(values,tuple) and len(values)>=5:
            path=str(values[2]).split('?',1)[0];status=values[4]
            if isinstance(status,int) and 200<=status<300:
                if path.startswith('/api/v1/tunnel/') and path.endswith('/frame'):
                    return False
        return True
