"""Small, deterministic Y-up mesh builder for the SDK's original courtyard.

All dimensions are metres. Primitives share a material batch within each
named structure. The exported GLB has no external paths or runtime scripts.
"""
from __future__ import annotations

from contextlib import contextmanager
import json
import math
import struct

import numpy as np


def sub(a, b):
    return a[0]-b[0], a[1]-b[1], a[2]-b[2]


def add(a, b):
    return a[0]+b[0], a[1]+b[1], a[2]+b[2]


def scale(a, t):
    return a[0]*t, a[1]*t, a[2]*t


def cross(a, b):
    return (a[1]*b[2]-a[2]*b[1], a[2]*b[0]-a[0]*b[2], a[0]*b[1]-a[1]*b[0])


def unit(v):
    n = math.hypot(*v)
    if n < 1e-9:
        raise ValueError('Degenerate normal')
    return scale(v, 1/n)


def linear(color):
    rgb = bytes.fromhex(color.lstrip('#'))
    if len(rgb) != 3:
        raise ValueError('Expected an RGB color')
    return [round((v/255/12.92 if v <= 10 else ((v/255+.055)/1.055)**2.4), 6) for v in rgb]


class Batch:
    def __init__(self):
        self.positions, self.normals, self.uv, self.colors, self.indices = [], [], [], [], []

    def surface(self, points, normals, tex, colors):
        base = len(self.positions)
        self.positions.extend(points)
        self.normals.extend(normals)
        self.uv.extend(tex)
        self.colors.extend(colors)
        for i in range(1, len(points)-1):
            self.indices.extend((base, base+i, base+i+1))


class Model:
    def __init__(self, materials):
        self.materials = materials
        self.parts = {}
        self.name = 'Campus'
        self.origin = (0, 0, 0)
        self.c, self.s = 1., 0.
        self.boxes = []
        self.walls = []

    def direction(self, p):
        x, y, z = p
        return self.c*x+self.s*z, y, -self.s*x+self.c*z

    def point(self, p):
        return add(self.origin, self.direction(p))

    @contextmanager
    def frame(self, name, center=(0, 0, 0), yaw=0):
        old = self.name, self.origin, self.c, self.s
        self.name = name or self.name
        self.origin = self.point(center)
        c, s = math.cos(yaw), math.sin(yaw)
        self.c, self.s = self.c*c-self.s*s, self.s*c+self.c*s
        try:
            yield self
        finally:
            self.name, self.origin, self.c, self.s = old

    def proxy(self, key, material, center, size, solid=True):
        """Axis-aligned SDK physics, produced alongside corresponding visuals."""
        if min(size) <= 0 or min(abs(self.s), abs(self.c)) > 1e-6:
            raise ValueError('Expected an orthogonal collision box')
        x, y, z = self.point(center)
        dx, dy, dz = map(abs, self.direction(size))
        point = [round(v*100, 4) for v in (-z, x, y)]
        extent = [round(v*100, 4) for v in (dz, dx, dy)]
        self.boxes.append(dict(id=key, center=point, size=extent, solid=solid,
                               color=self.materials[material]['color']))
        if solid:
            a, b, _ = point
            u, v, _ = extent
            self.walls.append([a-u/2, b-v/2, a+u/2, b+v/2])

    def face(self, mat, points, *, uv=None, tone=1., normals=None, colors=None):
        if len(points) not in (3, 4):
            raise ValueError('Expected a triangle or quad')
        group = self.parts.setdefault(self.name, {})
        if mat not in group:
            group[mat] = Batch()
        n = len(points)
        if normals is None:
            normal = self.direction(unit(cross(sub(points[1],points[0]),sub(points[2],points[0]))))
            normals = [normal]*n
        else:
            normals = [self.direction(p) for p in normals]
        if uv is None:
            w, h = self.materials[mat].get('tile', (1, 1))
            a = math.dist(points[0], points[1])/w
            b = math.dist(points[0], points[-1])/h
            uv = [(0, b), (a, b), (a, 0), (0, 0)][:n]
        if colors is None:
            colors = [(tone,)*3]*n
        group[mat].surface([self.point(p) for p in points], normals, uv, colors)

    def box(self, mat, center, size, tone=1., *, collision=None):
        x,y,z = center
        a,b,c = (v*.5 for v in size)
        if min(a,b,c) <= 0:
            raise ValueError('Expected positive box dimensions')
        pts = [(x+i*a, y+j*b, z+k*c) for k in (-1,1) for j in (-1,1) for i in (-1,1)]
        for ids, f in (((4,5,7,6),1), ((1,0,2,3),1), ((0,4,6,2),.96),
                       ((5,1,3,7),.96), ((6,7,3,2),1), ((0,1,5,4),.76)):
            self.face(mat, [pts[i] for i in ids], tone=tone*f)
        if collision is not None:
            self.proxy(collision, mat, center, size)

    def rod(self, mat, start, end, radius, tip=None, sides=8, tone=1., caps=True):
        """Tapered cylinder, including sloped branches and ironwork."""
        axis = unit(sub(end, start))
        tip = radius if tip is None else tip
        if min(radius, tip) <= 0 or sides < 3:
            raise ValueError('Invalid cylinder')
        u = unit(cross((0,1,0) if abs(axis[1])<.9 else (1,0,0),axis))
        v = cross(axis,u)
        slope = (radius-tip)/math.dist(start,end)
        circle = [add(scale(u,math.cos(math.tau*i/sides)),scale(v,math.sin(math.tau*i/sides)))
                  for i in range(sides)]
        base = [add(start,scale(q,radius)) for q in circle]
        top = [add(end,scale(q,tip)) for q in circle]
        normals = [unit(add(q,scale(axis,slope))) for q in circle]
        w, h = self.materials[mat].get('tile',(1,1))
        ds, dt = math.pi*(radius+tip)/sides/w, math.dist(start,end)/h
        for i in range(sides):
            j = (i+1)%sides
            self.face(mat,[base[i],base[j],top[j],top[i]],tone=tone,
                      uv=[(i*ds,dt),((i+1)*ds,dt),((i+1)*ds,0),(i*ds,0)],
                      normals=[normals[i],normals[j],normals[j],normals[i]])
            if caps:
                self.face(mat,[start,base[j],base[i]],tone=tone)
                self.face(mat,[end,top[i],top[j]],tone=tone)

    def ring(self, mat, center, radius, tube, sides=24, tone=1.):
        """A front-facing circular rail or wheel."""
        x,y,z = center
        rim = [(x+radius*math.cos(math.tau*i/sides), y+radius*math.sin(math.tau*i/sides), z)
               for i in range(sides)]
        for i in range(sides):
            self.rod(mat,rim[i-1],rim[i],tube,sides=5,tone=tone,caps=False)

    def binary(self, seed, *, title='Ginkgo Court'):
        """Write aligned GLB 2.0 buffers. Keep nodes editable by structure."""
        header = dict(asset=dict(version='2.0', generator='VibeZoo SDK / '+title,
                                 extras=dict(layout_seed=seed)),
                      scene=0, scenes=[dict(name=title, nodes=[])], nodes=[],
                      meshes=[], materials=[], buffers=[], bufferViews=[], accessors=[],
                      images=[], textures=[], samplers=[dict(magFilter=9729,minFilter=9987,
                                                            wrapS=10497,wrapT=10497)])
        data = bytearray()

        def push(key, record):
            idx = len(header[key])
            header[key].append(record)
            return idx

        def view(raw, target=None):
            data.extend(bytes(-len(data)%4))
            rec = dict(buffer=0, byteOffset=len(data), byteLength=len(raw))
            if target is not None:
                rec.update(target=target)
            data.extend(raw)
            return push('bufferViews',rec)

        def attribute(values, kind, bounds=False, color=False, index=False):
            if color:
                array = np.clip(np.rint(np.asarray(values,dtype=np.float32)*255),0,255).astype('u1')
                # Four bytes per vertex keep every element 4-byte aligned.
                array = np.pad(array,((0,0),(0,1)),constant_values=255)
                code = 5121
            elif index:
                code = 5123 if max(values)<65536 else 5125
                array = np.asarray(values, dtype='<u2' if code==5123 else '<u4')
            else:
                code = 5126
                array = np.asarray(values,dtype='<f4')
            if not np.isfinite(array).all():
                raise ValueError('Non-finite mesh attribute')
            rec = dict(bufferView=view(array.tobytes(),34963 if index else 34962), type=kind,
                       componentType=code,count=len(array))
            if bounds:
                rec.update(min=array.min(axis=0).tolist(),max=array.max(axis=0).tolist())
            if color:
                rec['normalized'] = True
            return push('accessors',rec)

        materials, textures = {}, {}
        for name, surfaces in self.parts.items():
            primitives = []
            for key, batch in surfaces.items():
                material = self.materials[key]
                if key not in materials:
                    pbr = dict(baseColorFactor=linear(material['color'])+[1],
                               metallicFactor=material.get('metal',0),
                               roughnessFactor=material.get('roughness',.84))
                    rec = dict(name=key,pbrMetallicRoughness=pbr)
                    if 'png' in material:
                        texture = material['png']
                        if texture not in textures:
                            image = push('images',dict(name=key, bufferView=view(texture), mimeType='image/png'))
                            textures[texture] = push('textures',dict(source=image,sampler=0))
                        pbr['baseColorTexture'] = dict(index=textures[texture])
                    if 'occlusion' in material:
                        ao = material['occlusion']
                        if ao not in textures:
                            image = push('images',dict(name='ground_ao', bufferView=view(ao), mimeType='image/png'))
                            textures[ao] = push('textures',dict(source=image,sampler=0))
                        rec['occlusionTexture'] = dict(index=textures[ao],texCoord=1)
                    if material.get('cutout'):
                        rec.update(alphaMode='MASK',alphaCutoff=.46,doubleSided=True)
                    elif material.get('two_sided'):
                        rec['doubleSided'] = True
                    if 'emission' in material:
                        rec['emissiveFactor'] = linear(material['emission'])
                    materials[key] = push('materials',rec)
                attrs = dict(POSITION=attribute(batch.positions,'VEC3',bounds=True),
                             NORMAL=attribute(batch.normals,'VEC3'),
                             COLOR_0=attribute(batch.colors,'VEC4',color=True))
                if 'png' in material:
                    attrs['TEXCOORD_0'] = attribute(batch.uv,'VEC2')
                if 'occlusion' in material:
                    coords = [((x+20)/40,(z+30)/40) for x,_,z in batch.positions]
                    attrs['TEXCOORD_1'] = attribute(coords,'VEC2')
                primitives.append(dict(attributes=attrs,
                                       indices=attribute(batch.indices,'SCALAR',index=True),
                                       material=materials[key]))
            mesh = push('meshes',dict(name=name, primitives=primitives))
            node = push('nodes',dict(name=name, mesh=mesh))
            header['scenes'][0]['nodes'].append(node)
        data.extend(bytes(-len(data)%4))
        header['buffers'].append(dict(byteLength=len(data)))
        info = json.dumps(header,separators=(',',':'),ensure_ascii=False,allow_nan=False).encode('utf8')
        info += b' '*(-len(info)%4)
        return (struct.pack('<4sIII4s',b'glTF',2,28+len(info)+len(data),len(info),b'JSON')
                + info + struct.pack('<I4s',len(data),b'BIN\0') + data)
