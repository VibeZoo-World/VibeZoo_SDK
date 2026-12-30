"""Ginkgo Court. An original seedable university quadrangle for VibeZoo.

The same construction pass lays out GLB meshes, named views and the planes
used in Web and MuJoCo tasks. The campus is fictional. No GIS or third-party
model is involved.
"""
from __future__ import annotations

import hashlib
import math
from math import pi, sin, cos
import random

from .academy_materials import palette, courtyard_ao
from .academy_mesh import Model, add, sub, scale, unit, cross


def _window(m, rng, x, y, z, w, h):
    """Recessed three-light windows, transoms, masonry lintels and sills."""
    shade = rng.choices(['glass','glass_light','glass_dark','amber'],[4,3,4,1])[0]
    m.box('dark',(x,y,z+.015),(w+.1,h+.10,.06))
    m.box(shade,(x,y,z+.05),(w-.04,h-.04,.045),rng.uniform(.76,1))
    m.box('stone',(x,y-h/2-.075,z+.10),(w+.42,.15,.36))
    m.box('chalk',(x,y+h/2+.11,z+.075),(w+.33,.18,.24))
    for i in (-1,1):
        m.box('stone',(x+i*(w/2+.065),y,z+.045),(.13,h+.04,.17))
        m.box('teal',(x+i*w/6,y,z+.09),(.044,h,.07))
    for t in (.18,-.12):
        m.box('timber',(x,y+h*t,z+.09),(w,.042,.08))
    m.box('bronze',(x,y+h*.42,z+.085),(w-.12,.022,.025),.68)


def _arch(m, x, spring, radius, top, depth, rng):
    """An open intrados, extruded reveals and separate stone voussoirs."""
    n = 15
    for i in range(n):
        a,b = i*pi/n,(i+1)*pi/n
        out = radius+.23

        def p(angle, r, z):
            return (x+r*cos(angle),spring+r*sin(angle),z)

        # Masonry above the opening on both sides of the arcade.
        for z in (0,-depth):
            pa,pb = p(a,out,z),p(b,out,z)
            strip = [pb,pa,(pa[0],top,z),(pb[0],top,z)]
            m.face('brick',strip if not z else list(reversed(strip)),tone=.9)
        m.face('base',[p(a,radius,.08),p(b,radius,.08),p(b,radius,-depth),p(a,radius,-depth)])
        for z in (.085,-depth-.035):
            lo,hi = a+.002,b-.002
            keystone = (i==n//2)
            r0,r1 = (radius-.055,out+.075) if keystone else (radius,out)
            z1 = z+(.035 if z>0 else -.035) if keystone else z
            band = [p(lo,r0,z1),p(lo,r1,z1),p(hi,r1,z1),p(hi,r0,z1)]
            m.face('chalk' if keystone else 'stone',band if z>0 else list(reversed(band)),tone=rng.uniform(.76,1))
            m.face('base',[p(lo,r1,z1),p(lo,r1,0 if z>0 else -depth),
                           p(hi,r1,0 if z>0 else -depth),p(hi,r1,z1)])


def _roof(m, x, y, z, width, depth, rise, inset):
    """Hipped ceramic roof with stone end caps and raised ridge tiles."""
    ridge = width/2-inset
    a,b = width/2,depth/2
    eaves = [(x-a,y,z+b),(x+a,y,z+b),(x+a,y,z-b),(x-a,y,z-b)]
    l,r = (x-ridge,y+rise,z),(x+ridge,y+rise,z)
    tw,th = width/2.1,math.hypot(b,rise)/2.4
    uv = [(0,th),(tw,th),(tw-inset/2.1,0),(inset/2.1,0)]
    m.face('slate',[eaves[0],eaves[1],r,l],uv=uv)
    m.face('slate',[eaves[2],eaves[3],l,r],uv=uv)
    for i,k in ((1,r),(3,l)):
        m.face('slate',[eaves[i],eaves[(i+1)%4],k],uv=[(0,th),(2*b/2.1,th),(b/2.1,0)])
    for i,corner in enumerate(eaves):
        m.rod('ceramic',corner,l if i in (0,3) else r,.118,sides=8)
    m.rod('ceramic',(l[0]-.31,l[1],z),(r[0]+.31,r[1],z),.15,sides=10)
    for sign in (-1,1):
        m.rod('ceramic',(x+sign*ridge,y+rise,z),(x+sign*(ridge+.38),y+rise+.21,z),.12,.065)
    m.box('timber',(x,y-.12,z),(width,.24,depth))
    m.box('teal',(x,y-.27,z),(width-.25,.105,depth-.24))


def _wing(m, rng, key, center, yaw, bays, pitch, main=False):
    width = pitch*bays
    depth = 7.6
    back = -2.66
    with m.frame(key,center,yaw):
        m.box('brick',(0,4.14,back-depth/2),(width,8.28,depth),collision=key+'-hall')
        m.box('base',(0,.36,back+.03),(width,.72,.12))
        m.box('brick',(0,6.535,back/2),(width,3.67,-back))
        m.box('timber',(0,4.62,back/2),(width,.14,-back))
        for y,h,d,mat in [(4.62,.19,.38,'stone'),(4.81,.14,.45,'chalk'),
                          (5.02,.26,.15,'base'),(8.23,.23,.3,'stone'),(8.46,.12,.58,'chalk')]:
            m.box(mat,(0,y,back-.95),(width+d,h,7.22+d))
        pillar = .72
        for i in range(bays+1):
            x = i*pitch-width/2
            m.box('brick',(x,2.275,-.26),(pillar,4.55,.52))
            m.proxy(f'{key}-pier-{i}','base',(x,1.31,-.25),(.94,2.62,.79))
            for y,h,w,d,mat in [(.26,.52,.94,.79,'base'),(.57,.11,.98,.85,'stone'),
                                (.69,.13,.84,.72,'chalk'),(2.41,.12,.81,.64,'stone'),
                                (2.51,.11,.94,.8,'chalk')]:
                m.box(mat,(x,y,-.26),(w,h,d))
            m.box('stone',(x,6.54,.06),(.22,3,.28))
            m.box('chalk',(x,8.04,.08),(.48,.17,.31))
            for j in (-1,1):
                m.box('teal',(x+j*.24,8.53,.15),(.16,.26,1.15))
        for i in range(bays):
            x = (i+.5)*pitch-width/2
            _arch(m,x,2.57,(pitch-pillar)/2-.23,4.56,.52,rng)
            if i == bays//2 or (not main and i%4==1):
                m.box('timber',(x,1.57,back+.08),(2.04,3.14,.18))
                for side in (-1,1):
                    xx=x+side*.46
                    m.box('wood',(xx,1.45,back+.17),(.91,2.86,.06))
                    m.box('glass_dark',(xx,2.09,back+.21),(.70,1.22,.05))
                    m.box('bronze',(x+side*.125,1.23,back+.28),(.053,.34,.08))
                m.box('stone',(x,3.23,back+.19),(2.4,.16,.47))
            else:
                _window(m,rng,x,2.05,back,1.86,2.26)
            if not main or i!=bays//2:
                _window(m,rng,x,6.65,0,1.93,2.19)
            m.box('iron',(x,4.33,-1.35),(.28,.09,.29))
            m.box('light',(x,4.21,-1.35),(.23,.2,.24))
        _roof(m,0,8.9,back-depth/2+1.25,width+1.85,depth-back+1.55,2.36,2.88)


def _tablet(m):
    """A pair of original stroke patterns, 知 and 行, on a timber nameboard."""
    m.box('timber',(0,6.7,.64),(3.56,1.35,.17))
    for sign in (-1,1):
        m.box('bronze',(sign*1.68,6.7,.74),(.045,1.21,.025))
        m.box('bronze',(0,6.7+sign*.56,.74),(3.39,.045,.025))
    strokes = (
        [[(2,0),(1,2.5),(0,3.5)],[(1.3,2),(5,2)],[(0,5),(5,5)],
         [(3.1,2),(2.6,6.5),(1.4,8.6),(0,10)],[(2.55,6.5),(4.8,9)],
         [(6,2),(6,9)],[(6,2),(9.6,2),(9.6,9)],[(6,8),(9.6,8)]],
        [[(3.1,0),(.2,2.8)],[(3.8,3),(.1,6.3)],[(2.1,4.7),(2.1,10)],
         [(5,1),(9.2,1)],[(4,4.3),(10,4.3)],[(8,4.3),(8,9.6),(6,9.5)]])
    for offset,letter in zip((-.68,.68),strokes):
        for path in letter:
            points = [(offset+(u-5)*.09,6.7+(5-v)*.089,.774) for u,v in path]
            for p,q in zip(points,points[1:]):
                m.rod('bronze',p,q,.035,sides=5)


def _tower(m, center):
    with m.frame('Clock tower',center):
        m.box('brick',(0,9.82,-2.14),(5.04,10.38,5.42))
        for i in (-1,1):
            m.box('stone',(i*2.37,9.52,.59),(.39,9.58,.28))
            m.box('chalk',(i*2.37,14.39,.65),(.61,.26,.48))
            for j in range(14):
                m.box('base',(i*2.37,5.2+j*.66,.74),(.39,.027,.032))
        _tablet(m)
        for y,d,h,mat in ((4.78,.26,.32,'stone'),(8.02,.15,.23,'chalk'),
                          (8.3,.48,.19,'stone'),(14.37,.23,.28,'stone'),(14.68,.5,.35,'chalk')):
            m.box(mat,(0,y,-2.14),(5.11+d,h,5.57+d))
        for i in range(-2,3):
            m.box('teal',(i*.69,9.07,.6),(.36,.9,.13))
            for j in range(5):
                m.box('bronze',(i*.69,8.75+j*.16,.695),(.37,.035,.08))
        clock_y=11.98
        m.rod('teal',(0,clock_y,.55),(0,clock_y,.85),1.98,sides=48)
        m.rod('clock',(0,clock_y,.849),(0,clock_y,.89),1.76,sides=48)
        m.ring('bronze',(0,clock_y,.9),1.8,.085,48)
        for i in range(60):
            a=i*pi/30
            length=.23 if i%5==0 else .07
            m.rod('iron',(1.59*sin(a),clock_y+1.59*cos(a),.91),
                  ((1.59-length)*sin(a),clock_y+(1.59-length)*cos(a),.91),
                  .052 if i%5==0 else .021,sides=5,caps=False)
        for a,r,w in ((-pi*.29,.96,.092),(pi*.267,1.31,.064)):
            m.rod('dark',(-.23*sin(a),clock_y-.23*cos(a),.94),
                  (r*sin(a),clock_y+r*cos(a),.94),w,.042,sides=6)
        m.rod('bronze',(0,clock_y,.94),(0,clock_y,1.02),.17,sides=16)
        _roof(m,0,15.24,-2.14,7.17,7.38,2.02,2.75)
        m.box('timber',(0,17.34,-2.14),(1.62,1.16,1.65))
        for i in (-1,1):
            m.box('teal',(i*.64,17.34,-1.3),(.18,1.18,.23))
        _roof(m,0,18.12,-2.14,2.85,2.88,1.23,1.21)
        m.rod('bronze',(0,19.22,-2.14),(0,20.18,-2.14),.115,.018)


def _lamp(m,name,x,z):
    with m.frame(name,(x,0,z)):
        m.proxy(name,'iron',(0,1.55,0),(.33,3.1,.33))
        m.rod('iron',(0,.02,0),(0,.32,0),.19,.14)
        m.rod('iron',(0,.32,0),(0,2.94,0),.087,.057)
        m.rod('iron',(0,2.94,0),(0,3.07,0),.084,.216)
        for y,r in ((.25,.16),(.45,.103),(2.81,.091),(3.07,.23),(3.56,.304)):
            m.rod('bronze',(0,y-.028,0),(0,y+.025,0),r)
        m.rod('light',(0,3.09,0),(0,3.54,0),.203,.274,sides=6)
        for k in range(6):
            a=k*math.tau/6
            m.rod('iron',(.21*cos(a),3.08,.21*sin(a)),(.286*cos(a),3.56,.286*sin(a)),
                  .018,sides=4,caps=False)
        m.rod('iron',(0,3.56,0),(0,3.8,0),.35,.04,sides=6)
        m.rod('bronze',(0,3.79,0),(0,3.94,0),.06,.008)


def _bench(m,name,x,z,yaw):
    with m.frame(name,(x,0,z),yaw):
        m.proxy(name,'wood',(0,.46,0),(1.95,.92,.66))
        for i in range(5):
            m.box('wood',(0,.45,-.23+i*.115),(1.92,.077,.104))
        for i in range(3):
            m.box('wood',(0,.63+i*.154,-.25-i*.035),(1.92,.126,.065))
        for side in (-.78,.78):
            m.box('iron',(side,.38,0),(.079,.095,.64))
            m.rod('iron',(side,.39,-.18),(side,1.05,-.38),.042)
            for end in (-1,1):
                m.rod('iron',(side,0,end*.28),(side,.68,end*.17),.039)
            m.box('iron',(side,.69,.005),(.082,.073,.53))


def _sprig(m, material, start, end, width, angle, tint):
    axis = unit(sub(end,start))
    right = cross(axis,(sin(angle),.13,cos(angle)))
    if math.hypot(*right)<1e-6:
        return
    right = scale(unit(right),width*.5)
    points = [sub(start,right),add(start,right),add(end,right),sub(end,right)]
    normal = unit(add(scale(unit(cross(right,axis)),.35),(0,.78,0)))
    base = scale(tint,.73)
    m.face(material,points,uv=[(0,1),(1,1),(1,0),(0,0)],
           normals=[normal]*4,colors=[base,base,tint,tint])


def _tree(m,rng,key,x,z,height,radius):
    """Taper and branch individual trunks. The bottom two metres stay clear."""
    with m.frame(key,(x,.02,z)):
        trunk = .035*height
        drift = rng.uniform(-.26,.26)
        old=(0,0,0)
        for index,(h,r) in enumerate(((.08,.81),(.42,.58),(.67,.34),(.93,.09))):
            end = (drift*h, h*height, .13*sin(index))
            m.rod('bark',old,end,trunk,trunk*r,sides=9,caps=False)
            old=end
            trunk*=r
        m.proxy(key,'bark',(0,1.46,0),(.46,2.92,.46))
        start = rng.uniform(0,math.tau)
        tint = rng.uniform(.78,1.)
        for i in range(15):
            f=i/15
            angle=start+i*2.39996
            ux,uz=cos(angle),sin(angle)
            h0=2.23+f*(height*.8-2.23)
            reach=radius*rng.uniform(.73,1.13)*(.88+.25*sin(pi*f)-.42*f*f)
            rise=min(height-h0,rng.uniform(.19,.37)*height)
            root=(drift*h0/height,h0,.08)
            elbow=add(root,(ux*reach*.48,rise*.43,uz*reach*.48))
            end=add(root,(ux*reach,rise,uz*reach))
            m.rod('bark',root,elbow,.088*(1-.48*f),.049,6,caps=False)
            m.rod('bark',elbow,end,.052,.012,5,caps=False)
            for sign in (-1,1):
                a=angle+sign*rng.uniform(.43,.94)
                tip=add(elbow,(cos(a)*reach*.58,rise*rng.uniform(.42,.82),sin(a)*reach*.58))
                m.rod('bark',elbow,tip,.034,.009,4,caps=False)
                for pos in (tip,end):
                    for j in range(3):
                        theta=a+j*2.094+rng.uniform(-.15,.15)
                        direction=(cos(theta)*.81,rng.uniform(.43,1.24),sin(theta)*.81)
                        base=add(pos,scale(direction,-.4))
                        size=rng.uniform(1.22,1.87)
                        light=tint*(.66+.33*(pos[1]/height))*rng.uniform(.82,1)
                        color=(light,light*rng.uniform(.7,1),light*rng.uniform(.52,1))
                        _sprig(m,'leaf',base,add(base,scale(direction,size)),size*1.38,theta+.6,color)
        for a in range(5):
            u=a*math.tau/5
            m.rod('bark',(0,.48,0),(.64*cos(u),.016,.64*sin(u)),.14,.063,sides=5,caps=False)


def _garden(m,rng,key,x,z,width,depth):
    with m.frame(key,(x,0,z)):
        m.box('lawn',(0,.087,0),(width,.17,depth))
        m.proxy(key,'lawn',(0,.24,0),(width+.1,.48,depth+.1))
        for s in (-1,1):
            m.box('base',(s*width/2,.101,0),(.19,.2,depth+.18))
            m.box('stone',(s*width/2,.225,0),(.206,.07,depth+.18))
            m.box('base',(0,.101,s*depth/2),(width,.2,.19))
            m.box('stone',(0,.225,s*depth/2),(width,.07,.206))
        for i in range(18):
            x1=rng.uniform(-width*.44,width*.44)
            z1=rng.uniform(-depth*.43,depth*.43)
            for n in range(6):
                a=n*math.tau/6
                p=(x1,.17,z1)
                q=add(p,(.42*cos(a),rng.uniform(.3,.76),.42*sin(a)))
                tint=rng.uniform(.52,.89)
                _sprig(m,'shrub',p,q,.9,a+.71,(tint*.92,tint,tint*.8))


def _bicycle(m,name,x,z,yaw,color):
    with m.frame(name,(x,0,z),yaw):
        m.proxy(name,'iron',(0,.6,0),(1.84,1.2,.59))
        for dx in (-.55,.55):
            m.ring('dark',(dx,.36,0),.339,.022,24)
            m.ring('base',(dx,.36,0),.314,.012,20)
            for i in range(12):
                a=i*pi/6
                m.rod('base',(dx,.36,0),(dx+.31*cos(a),.36+.31*sin(a),0),.0038,sides=3,caps=False)
        rear=(-.55,.36,0)
        hub=(-.03,.31,0)
        seat=(-.19,.86,0)
        fork=(.41,.81,0)
        for a,b in ((rear,hub),(rear,seat),(hub,seat),(seat,fork),(hub,fork),(fork,(.55,.36,0))):
            m.rod(color,a,b,.024,sides=6,caps=False)
        m.rod('iron',seat,(-.215,.98,0),.018)
        m.box('saddle',(-.215,.99,0),(.26,.065,.15))
        m.rod('iron',fork,(.35,1.04,0),.017)
        m.rod('iron',(.35,1.04,-.26),(.35,1.04,.26),.023)


def _leaves(m,rng):
    with m.frame('Fallen leaves'):
        for _ in range(1300):
            z=rng.uniform(-23.6,5.7)
            x=rng.choice((-1,1))*min(12.1,abs(rng.gauss(3.67,2.55)))
            a = rng.uniform(0,math.tau)
            r = rng.uniform(.028,.071)
            vec=(cos(a)*r,0,sin(a)*r)
            normal=(-sin(a)*r,0,cos(a)*r)
            p=(x,.012+rng.uniform(.002,.007),z)
            corner=add(add(p,vec),(0,r*.17,0))
            m.face('fallen',[p,add(corner,scale(normal,.66)),add(corner,scale(vec,.1)),
                             sub(corner,scale(normal,.66))],tone=rng.uniform(.51,.97))


def _shelterbelt(m, rng, x, z, height):
    """Low-cost canopy silhouettes for the far bank beyond the roofline."""
    with m.frame(None,(x,-.33,z)):
        m.rod('bark',(0,0,0),(0,height*.7,0),.32,.14,6,caps=False)
        color = rng.choice(('shrub','shrub','leaf'))
        for j in range(17):
            a = j*2.399963
            s = 1-j/17
            arm = s*rng.uniform(2.3,4.2)
            base=(arm*cos(a),height*(.75-.41*s),arm*sin(a))
            tip=add(base,(1.8*cos(a),height*rng.uniform(.32,.6),1.8*sin(a)))
            if j%3==0:
                m.rod('bark',(0,base[1]*.63,0),base,.093,.043,4,caps=False)
            tint=rng.uniform(.59,.96)
            _sprig(m,color,base,tip,5.4,a+.52,(tint,tint,tint*.87))


def _enclosure(m, rng, half, hall):
    # The two arcades end at an enclosed screen. No walkable corner leads
    # outside the paving, even when the seed changes the bay spacing.
    with m.frame('Arcade end walls'):
        for side in (-1,1):
            xx=side*(half+1.33)
            m.box('brick',(xx,2.38,hall-.24),(3.62,4.76,.54),collision=f'end-wall-{side}')
            m.box('base',(xx,.32,hall+.06),(3.1,.64,.14))
            _window(m,rng,xx,2.23,hall+.03,1.59,2.26)
            # Cap the perpendicular passage as well. Its outside edge is
            # behind the end screen and must meet the north building.
            with m.frame(f'North return {side}',(side*(half-.46),0,hall-1.59),-side*pi/2):
                m.box('brick',(0,4.16,-.25),(2.88,8.32,.5),collision=f'return-{side}')
                m.box('base',(0,.36,.03),(2.62,.72,.12))
                m.box('stone',(0,4.61,.055),(2.58,.16,.23))
                _window(m,rng,0,2.21,0,1.32,2.27)
    with m.frame('Campus grounds'):
        m.materials['park']=dict(m.materials['lawn'])
        m.materials['path']=dict(m.materials['paving'])
        m.box('park',(0,-.61,-8),(277,.56,268))
        # Distant roofs break up the skyline through the high view.
        distant=random.Random(418)
        for side in (-1,1):
            for i in range(6):
                x=side*(7.6+i*13.9)
                z=distant.uniform(-58,-45)
                h=distant.uniform(6.3,12.5)
                m.box('brick',(x,h/2,z),(12.1,h,9.6),tone=.61)
                for y in (.31,h-.65):
                    m.box('base',(x,y,z),(12.43,.33,9.87))
                m.box('stone',(x,h*.5,z),(12.32,.2,9.91))
                _roof(m,x,h,z,13.15,10.24,2.61,3.13)
                for dx in (-4,-2,0,2,4):
                    for y in (2.35,h-2.2):
                        m.box('glass_light',(x+dx,y,z+4.805),(1.15,1.6,.17))
        for side in (-1,1):
            for i in range(12):
                _shelterbelt(m,distant,side*(i*4.8+2.),distant.uniform(-40.4,-36.1),
                             distant.uniform(7.6,13.3))
                _shelterbelt(m,distant,side*distant.uniform(29.,35.),i*5.5-36.,
                             distant.uniform(6.5,10.7))
        for z in (14.1,25.4):
            m.box('path',(0,-.30,z),(126,.12,4.4))
        for i in range(-4,5):
            x=i*13.2
            h=rng.uniform(5.8,11.5)
            m.box('brick',(x,h/2,33.4),(11.52,h,8.3))
            m.box('teal',(x,h+.06,33.4),(12,.37,8.8))
            for dx in (-4,-2,0,2,4):
                for y in (2.25,h-2.24):
                    m.box('glass',(x+dx,y,29.2),(1.12,1.54,.20))


def build(seed, defaults):
    if type(seed) is not int or not 0 <= seed < 2**32:
        raise ValueError('Choose an integer layout seed between 0 and 4294967295')
    rng = random.Random(seed)
    autumn = seed%4 != 1
    m = Model(palette(seed,autumn))
    # The storeys, gardens and doors share one source of metric coordinates.
    pitch = rng.choice((3.9,4.,4.1))
    half = 3.5*pitch+.31
    n_bays = rng.choice((7,8,9))
    length = rng.choice((30.5,31.,31.5))
    hall = -24.5
    with m.frame('Quadrangle paving'):
        m.box('paving',(0,-.15,-9.7),(37,.3,38.8))
        m.proxy('courtyard','stone',(0,-.15,-9.7),(37,.3,38.8),False)
        for s in (-1,1):
            for width,offset,mat in ((.18,2.10,'base'),(.09,2.26,'chalk')):
                m.box(mat,(s*offset,.003,-9.9),(width,.006,33.6))
        for z in (-22.75,-11.93,-9.23,1.22):
            m.box('base',(0,.006,z),(2*half,.007,.16))
    _wing(m,rng,'North hall',(0,0,hall),0,7,pitch,True)
    _tower(m,(0,0,hall))
    for side,tag in ((-1,'West'),(1,'East')):
        _wing(m,rng,tag+' arcade',(side*half,0,hall+length/2),-side*pi/2,n_bays,length/n_bays)
        for i,(z,d) in enumerate(((-17.31,8.43),(-4.63,8.15))):
            _garden(m,rng,f'{tag}-garden-{i}',side*7.58,z,7.04,d)
            for j in (-1,1):
                _tree(m,rng,f'{tag}-ginkgo-{i}-{j}',side*rng.uniform(5.45,7.62),z+j*2.08,
                      rng.uniform(7.35,9.83),rng.uniform(2.53,3.31))
            _tree(m,rng,f'{tag}-young-tree-{i}',side*9.53,z+.58,rng.uniform(4.86,6.16),2.01)
            _bench(m,f'{tag}-bench-{i}',side*3.39,z+rng.uniform(-.65,.65),-side*pi/2)
        for i,z in enumerate((-20.37,-13.42,-7.87,-1.29)):
            _lamp(m,f'{tag}-lamp-{i}',side*3.26,z)
        for i in range(3):
            _bicycle(m,f'{tag}-cycle-{i}',side*(6.8+.53*i),.82,pi/2,
                     rng.choice(('fabric','iron','teal','bronze')))
    with m.frame('Garden boundary'):
        m.box('brick',(0,.65,5.85),(2*half+6,1.3,.36),collision='south-wall')
        m.box('stone',(0,1.33,5.85),(2*half+6,.1,.51))
        for x in range(-16,17,4):
            m.box('brick',(x,1.08,5.85),(.58,2.16,.58))
            m.box('stone',(x,2.21,5.85),(.82,.16,.82))
            m.box('teal',(x,2.4,5.85),(.48,.25,.48))
    for i in range(-2,3):
        _tree(m,rng,f'South-ginkgo-{i}',i*5.03,8.05,rng.uniform(7.1,10.8),3.58)
    _enclosure(m,rng,half,hall)
    _leaves(m,rng)
    occlusion = courtyard_ao(m.boxes)
    m.materials['paving']['occlusion'] = occlusion
    glb = m.binary(seed)
    # The 16.2 m tracking leg takes 18 s at the reference target speed.
    # Both walkers pass through the open cross-lane at separate times,
    # leaving clearance for the target's full 81–99 cm/s randomized range.
    cfg = dict(defaults)
    cfg.update(name='Ginkgo Court', layout_seed=seed, scene='level.glb', geometry=m.boxes,
               license='Set your license before sharing',
               walls_cm=m.walls, origin='Original procedural campus, VibeZoo SDK',
               rng='layout_seed controls architecture, season and planting. Episode seed controls sunlight.',
               safe_start=[[0,0,86],[290,0,86],[1910,0,86]],
               navigation=dict(goal=[1750,0,86],tolerance_cm=40),
               # Allow the default 93 cm/s cruise to cover the 17.5 m route
               # and slow down before the goal at the standard 140 ms step.
               horizon=dict(defaults['horizon'], person_following=129, visual_navigation=144),
               crowd=[dict(position=[955,-1008,86],speed=109,heading=90),
                      dict(position=[1120,1221,86],speed=110,heading=-90)],
               season='autumn' if autumn else 'summer',
               collision_model='Conservative boxes for walls, obstacles and planting beds',
               layout_info=dict(bays=n_bays, width_m=round(2*half,2), length_m=length),
               views=[dict(name='Clock tower',eye=[.15,1.68,2.85],look=[.1,4.1,-23.1]),
                      dict(name='West arcade',eye=[-half-1.23,1.72,2.18],look=[-half+.2,1.7,-8]),
                      dict(name='Ginkgo walk',eye=[-2.16,1.62,-9.42],look=[5.9,3.24,-18]),
                      dict(name='Courtyard',eye=[-7.6,22.3,18.2],look=[.8,5.05,-12.7])])
    cfg['dependencies']=dict(defaults['dependencies'],**{'level.glb':hashlib.sha256(glb).hexdigest()})
    return cfg,glb
