"""Seeded surface and foliage materials for Ginkgo Court. No asset downloads."""
from __future__ import annotations

import io
import math
import random

import numpy as np
from PIL import Image, ImageDraw


def _png(image):
    stream = io.BytesIO()
    image.save(stream, format='PNG', compress_level=6)
    return stream.getvalue()


def _tile(kind, seed):
    """A seamless physical repeat. The geometry supplies metre-based UVs."""
    rng = np.random.default_rng(seed)
    w, h = 512, 256 if kind == 'brick' else 512
    y,x = np.mgrid[0:h,0:w].astype(np.float32)
    x=(x+.5)/w
    y=(y+.5)/h
    def sin(a):
        return np.sin(a*math.tau)
    fine = rng.normal(0,1,(h,w)).astype(np.float32)
    cloud = sin(3*x+y)*sin(5*y-x)+.55*sin(15*x+9*y)*sin(12*y-3*x)
    if kind in ('brick','paving'):
        brick = kind == 'brick'
        cols,rows = (10,15) if brick else (5,8)
        v = y*rows
        u = x*cols+np.floor(v)%2*.5
        i,j = np.floor(u).astype(int)%cols,np.floor(v).astype(int)%rows
        tint = rng.normal(0,1,(rows,cols))[j,i]
        warp = .08*cloud+.05*fine
        dx = np.abs((u+.5)%1-.5)*(w/cols)+warp
        dy = np.abs((v+.5)%1-.5)*(h/rows)+warp
        edge = np.minimum(dx,dy)
        if brick:
            body = np.array([158.,77.,49.])+tint[...,None]*[13,10,7]
            mortar = [196,174,141]
            grain = cloud*6+fine*7
        else:
            body = np.array([181.,168.,146.])+tint[...,None]*[7,7,8]
            mortar = [92,83,70]
            grain = cloud*3+fine*5
        fill = np.clip((edge-.55)*1.7,0,1)[...,None]
        bevel = np.where((edge<2.25)&(edge>1.0),np.sign(.5-v%1)*10,0)
        rgb = body*fill+mortar*(1-fill)+(grain+bevel)[...,None]
    elif kind=='slate':
        rib = (x*14)%1
        row = (y*8)%1
        wave = sin(rib-.18)*15+np.exp(-((rib-.32)/.16)**2)*24
        rim = np.where(row<.045,-42,0)+np.where(row>.93,15,0)
        rgb = [56,89,87]+(wave+rim+cloud*4+fine*4)[...,None]
    elif kind=='lawn':
        blade = rng.random((h,w))
        rgb = [94.,110.,62.]+(cloud*11+fine*11+sin(101*x+23*y)*7)[...,None]
        rgb += (blade<.095)[...,None]*[31,30,8]
    elif kind=='bark':
        ridge = sin(x*19+sin(2*y)*.13+sin(7*y)*.04)+sin(39*x+sin(y*3)*.42)
        rgb = [103.,76.,57.]+(ridge*12+fine*6+cloud*5)[...,None]
    elif kind=='wood':
        lines = sin(19*y+sin(y*3+2*x)*.7+sin(x*3)*.12)
        rgb = [131.,72.,43.]+(lines*7+fine*4+cloud*6)[...,None]
    else:
        raise ValueError(kind)
    # Keep the projects small. Five-bit channels are enough for these matte surfaces.
    image = np.clip(np.rint(rgb/4)*4,0,255).astype('u1')
    return _png(Image.fromarray(image))


def _spray(seed, golden):
    """Procedural cut-out sprays with a forked stem and fan-shaped leaves."""
    rng = random.Random(seed)
    size = 384
    image = Image.new('RGBA',(size,size))
    pen = ImageDraw.Draw(image)
    def branch(p, angle, length, thick):
        q = p[0]+length*math.cos(angle),p[1]+length*math.sin(angle)
        pen.line((p,q),fill=(111,78,31,255) if golden else (67,76,29,255),width=thick)
        return q
    def leaf(p, angle, r):
        hue = rng.uniform(.75,1.1)
        color = (247, rng.randint(153,218), rng.randint(15,54)) if golden else (115,147,64)
        color = tuple(min(255,int(v*hue)) for v in color)
        a = branch(p,angle,r*.38,1)
        points = [a]
        for i in range(-5,6):
            n = angle+i*.178
            length = r*(rng.uniform(.94,1.05) if i else .76)
            points.append((a[0]+length*math.cos(n),a[1]+length*math.sin(n)))
        pen.polygon(points,fill=(*color,255))
        pen.line((a,points[4]),fill=(*[min(255,v+18) for v in color],255),width=1)
    for k in range(-3,4):
        theta = -math.pi/2+k*.205
        stem = (size*.5,size*.94)
        for n in range(6):
            bend=theta+rng.uniform(-.13,.13)
            stem=branch(stem,bend,rng.uniform(35,46),max(1,4-n))
            for side in (-1,1):
                arm = branch(stem,bend+side*rng.uniform(.5,1.12),rng.uniform(20,44),2)
                for i in range(4):
                    leaf(arm,bend+side*.4+(i-1.5)*.84+rng.uniform(-.2,.2),rng.uniform(12,23))
    return _png(image)


def courtyard_ao(boxes):
    """Bake a static contact approximation in the floor's second UV set.

    The atlas spans 40 m along each axis. A soft, broad falloff under the
    arcades sits over a short contact term. Sun shadows remain dynamic.
    """
    n = 1024
    factor = n/40
    image = np.ones((n,n),np.float32)
    for box in boxes:
        if not box['solid']:
            continue
        sx,sy,h = [v/100 for v in box['size']]
        a,b,_ = [v/100 for v in box['center']]
        radius = min(1.9, .22+.29*h)
        x0 = max(0,int((b+20-sy/2-2*radius)*factor))
        x1 = min(n,int((b+20+sy/2+2*radius)*factor)+1)
        y0 = max(0,int((30-a-sx/2-2*radius)*factor))
        y1 = min(n,int((30-a+sx/2+2*radius)*factor)+1)
        if not (x1>x0 and y1>y0):
            continue
        x = (np.arange(x0,x1,dtype=np.float32)+.5)/factor - 20
        z = (np.arange(y0,y1,dtype=np.float32)+.5)/factor - 30
        dx = np.maximum(0,np.abs(x-b)-sy/2)
        dz = np.maximum(0,np.abs(z+a)-sx/2)
        d2 = np.square(dx)[None,:]+np.square(dz)[:,None]
        cover = min(1,.20+.38*min(sx,sy)+.08*h)
        image[y0:y1,x0:x1] *= (1-.52*cover*np.exp(-d2/(radius*radius))
                                 -.48*np.exp(-d2/.031))
    return _png(Image.fromarray(np.rint(np.maximum(.09,image)*255).astype(np.uint8)))


def palette(seed, autumn=True):
    colors = dict(masonry='#a64f35',brick='#ffffff',paving='#ffffff',slate='#e6f1ef',
                  lawn='#f2f1d1',bark='#ffffff',wood='#ffffff',stone='#d5c7aa',
                  chalk='#ecdfbe',base='#948a75',gravel='#b2a385',iron='#223433',
                  bronze='#a87b3e',timber='#493029',teal='#335857',dark='#142322',
                  glass='#446474',glass_light='#7c959e',amber='#d59954',
                  glass_dark='#253b49',ceramic='#244949',fabric='#9e3030',
                  leaf='#ffffff',shrub='#eaf0d6',fallen='#f3b42d' if autumn else '#b5c451',
                  bed='#504836',clock='#ffefc5',light='#ffeec0',saddle='#64381f')
    result = {key:dict(color=value) for key,value in colors.items()}
    for i,(key,tile) in enumerate(dict(brick=(2.5,1.2),paving=(3.5,2.8),slate=(2.1,2.4),
                                      lawn=(3,3),bark=(1.5,2.8),wood=(2,.7)).items()):
        result[key].update(png=_tile(key,seed+i),tile=tile)
    result['leaf'].update(png=_spray(seed+23,autumn),cutout=True,roughness=.86)
    result['shrub'].update(png=_spray(seed+42,False),cutout=True)
    result['fallen'].update(two_sided=True)
    result['light'].update(emission='#ffe0a1')
    result['clock'].update(emission='#7d6235')
    result['amber'].update(emission='#c57d3a')
    for key in ('iron','bronze','ceramic','glass','glass_light','glass_dark'):
        result[key].update(metal=.2,roughness=.36)
    return result
