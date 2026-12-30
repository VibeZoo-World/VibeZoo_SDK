"""Observation-only, scale-adaptive person-following baseline."""
from __future__ import annotations

import numpy as np
from PIL import Image


class AppearanceTracker:
    """Local colour template search with gradual scale changes and an abstention state.

    Only the first RGB bounding box and subsequent RGB frames enter the tracker.
    Position, scale and colour refer to the last confident *visible* match.
    No simulator coordinates, depth, segmentation labels or actor IDs are read.
    """
    def __init__(self, spec):
        if spec['task'] != 'person_following':
            raise ValueError('The appearance policy is for person_following')
        self.speed = min(80, spec['max_speed'])
        self.turn_limit = spec['max_turn']
        self.fov = spec['fov']
        self.position = None

    @staticmethod
    def _features(rgb):
        # Keep a little luminance information with opponent colours. A
        # change of lighting should matter less than a different jacket.
        color = rgb.astype(np.float32)
        grey = color.mean(axis=-1,keepdims=True)
        return color - .64*grey

    def __call__(self, obs):
        w,h = 192,108
        rgb = Image.fromarray(obs['rgb']).resize((w,h),getattr(Image,'Resampling',Image).BILINEAR)
        frame = self._features(np.asarray(rgb))
        if 'target_box' in obs:
            self.position = None
            box = obs['target_box']
            if box is None:
                raise ValueError('No target visible in reset frame')
            a,b,c,d = box
            if not (0 <= a < c <= 1 and 0 <= b < d <= 1):
                raise ValueError('Expected a normalized target box')
            self.position = np.array([(a+c)*w*.5-.5,(b+d)*h*.5-.5])
            # Measure the inner body. Discard the box edge at which background
            # pixels and hair silhouettes would dominate template error.
            self.rx = max(1.,(c-a)*w*.34)
            self.ry = max(1.,(d-b)*h*.36)
            self.scale = 1.
            self.missed = 0
            self.errors = []
            ox,oy = self._offsets(1.)
            self.base = self._samples(frame,*np.rint(self.position).astype(int),ox,oy)
            self.recent = self.base.copy()
        elif self.position is None:
            raise ValueError('Reset with a target box before tracking')
        else:
            sx,sy = self.position
            radius = max(5,min(18,round(self.rx*self.scale*.9)+self.missed))
            vertical = max(3,round(radius*.63))
            x,y = np.rint(self.position).astype(int)
            xx,yy = np.meshgrid(np.arange(x-radius,x+radius+1),np.arange(y-vertical,y+vertical+1))
            valid=(xx>=0)&(xx<w)&(yy>=0)&(yy<h)
            xs,ys=xx[valid],yy[valid]
            motion = ((xs-sx)**2+(ys-sy)**2)/radius**2
            best = None
            for ratio in (1.,.94,1.06):
                scale = np.clip(self.scale*ratio,.39,1.65)
                ox,oy = self._offsets(scale)
                samples = self._samples(frame,xs[:,None,None],ys[:,None,None],ox,oy)
                raw = .42*np.abs(samples-self.base)+.58*np.abs(samples-self.recent)
                # Cap isolated outliers from specular highlights or thin poles.
                distance = np.minimum(raw,48).mean(axis=(1,2,3))
                cost = distance+3.6*motion+4*abs(1-ratio)
                i = int(cost.argmin())
                candidate = cost[i],distance[i],xs[i],ys[i],scale,samples[i]
                if best is None or cost[i]<best[0]:
                    best = candidate
            _,error,x,y,scale,patch = best
            # A sudden appearance change during an otherwise stable track
            # usually means that an occluder has taken over the patch.
            limit = 12. if len(self.errors)<6 else float(np.clip(2.1*np.median(self.errors)+1,5.,12.))
            if error>limit or abs(x-sx)>max(3,self.rx*self.scale*.55)+self.missed*.35:
                self.missed=min(12,self.missed+1)
                return dict(speed=self.speed,turn=0,lock=None)
            self.missed=0
            self.errors = (self.errors+[float(error)])[-16:]
            self.position=np.array([x,y])
            self.scale=scale
            self.recent=.89*self.recent+.11*patch
        lock=((self.position+.5)/[w,h]).tolist()
        yaw=(lock[0]-.5)*self.fov
        return dict(speed=self.speed,turn=max(-self.turn_limit,min(1.1*yaw,self.turn_limit)) if abs(yaw)>=1 else 0,
                    lock=lock)

    def _offsets(self, scale):
        dx=np.rint(np.linspace(-1,1,7)*self.rx*scale).astype(int)
        dy=np.rint(np.linspace(-1,1,13)*self.ry*scale).astype(int)
        return dx[None,:],dy[:,None]

    @staticmethod
    def _samples(frame,x,y,ox,oy):
        return frame[np.clip(y+oy,0,frame.shape[0]-1),np.clip(x+ox,0,frame.shape[1]-1)]
