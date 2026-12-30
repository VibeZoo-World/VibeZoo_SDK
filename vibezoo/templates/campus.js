// Browser-native, fixed-step example. Distances use centimetres and yaw uses degrees.
(async () => {
  const academy = window.VZAcademy
  const cfg = window.VZEmbedded?.config || await (await fetch("vibezoo.json")).json()
  const T = THREE, canvas = document.querySelector("canvas")
  const renderer = new T.WebGLRenderer({canvas, antialias:true, preserveDrawingBuffer:true})
  const scene = new T.Scene(), camera = new T.PerspectiveCamera(58, 16/9, 1, 15000)
  const sky = new T.Color(0xcce3f3)
  scene.background = sky
  const hemisphere = new T.HemisphereLight(0xf6f8ff,0xffdac0,1.7)
  scene.add(hemisphere)
  const sun = new T.DirectionalLight(0xfffcdf,2)
  sun.position.set(1000,2400,1200)
  scene.add(sun)
  const rad = x => x * Math.PI/180
  const objects = []
  function mesh(parent, geom, color, x, y, z, actor=0) {
    const m = new T.Mesh(geom,new T.MeshStandardMaterial({color}))
    m.position.set(y,z,-x)
    m.userData.mask = new T.MeshBasicMaterial({color:0x000000})
    m.userData.mask.color.setRGB(actor/255,0,0)
    m.userData.visible = m.material
    objects.push(m)
    parent.add(m)
    return m
  }
  if (academy) await academy.populate({cfg,T,renderer,canvas,scene,camera,hemisphere,sun,objects})
  else for (const b of cfg.geometry) {
    const [x,y,z] = b.size
    mesh(scene,new T.BoxGeometry(y,z,x),b.color,...b.center).name = b.id
  }
  const fixed = objects.length
  const people = []
  function person(name, p, yaw, speed) {
    const n = people.length+1, group = new T.Group()
    scene.add(group)
    if (academy) {
      const walk = academy.person({group,n,T,mesh})
      people.push({name,p:[...p],yaw,speed,group,walk})
      return
    }
    mesh(group,new T.SphereGeometry(15,12,10),0xc5906d,0,0,61,n)
    mesh(group,new T.CapsuleGeometry(20,23,5,12),n===1 ? 0xb83719 : 0xb14835,0,0,17,n)
    const legs = [-1,1].map(s=>mesh(group,new T.CapsuleGeometry(8,51,5,10),0x202e43,0,s*11,-46,n))
    for (const s of [-1,1]) mesh(group,new T.CapsuleGeometry(6,48,4,8),0xb83719,0,s*24,10,n)
    people.push({name,p:[...p],yaw,speed,group,legs})
  }
  let actor, options, ticks, collision
  function blocked([x,y,z]) {
    const r = options.radius_cm
    return cfg.walls_cm.some(([a,b,c,d])=>x>=a-r&&x<=c+r&&y>=b-r&&y<=d+r) ||
      people.some(o=>Math.hypot(x-o.p[0],y-o.p[1]) < r+25 && Math.abs(z-o.p[2])<110)
  }
  function advance(p, yaw, dist) {
    return [p[0]+dist*Math.cos(rad(yaw)), p[1]+dist*Math.sin(rad(yaw)),p[2]]
  }
  const mask = new T.WebGLRenderTarget(canvas.width,canvas.height)
  const pixels = new Uint8Array(canvas.width*canvas.height*4)
  function segmentation() {
    const w=canvas.width,h=canvas.height, boxes={}
    for (const m of objects) m.material=m.userData.mask
    scene.background=new T.Color(0)
    renderer.setRenderTarget(mask)
    renderer.render(scene,camera)
    renderer.readRenderTargetPixels(mask,0,0,w,h,pixels)
    renderer.setRenderTarget(null)
    for (const m of objects) m.material=m.userData.visible
    scene.background=sky
    for(let j=0;j<w*h;j++) {
      const o=people[pixels[4*j]-1]
      if (!o) continue
      const x=(j%w)/w, y=(h-1-Math.floor(j/w))/h
      const b=boxes[o.name] ||= [1,1,0,0]
      b[0]=Math.min(b[0],x); b[1]=Math.min(b[1],y)
      b[2]=Math.max(b[2],x); b[3]=Math.max(b[3],y)
    }
    return boxes
  }
  function observe() {
    const t=ticks*options.dt
    for(const o of people) {
      o.group.position.set(o.p[1],o.p[2],-o.p[0])
      o.group.rotation.y=-rad(o.yaw)
      if (o.walk) o.walk(t,o.speed)
      else o.legs.forEach((leg,i)=>leg.rotation.x=(i?1:-1)*.3*Math.sin(t*7))
    }
    camera.position.set(actor.p[1],actor.p[2]+52,-actor.p[0])
    camera.rotation.set(academy?.pitch ?? -.15,-rad(actor.yaw),0,"YXZ")
    renderer.render(scene,camera)
    const follow=options.task==="person_following"
    return {t,player:actor.p,heading:actor.yaw,target:follow?people[0].p:options.goal,
            boxes:follow?segmentation():null,crowd:people.slice(follow?1:0).map(o=>o.p),collision}
  }
  function reset(seed, opts={}) {
    if (academy) academy.prepareTask()
    options={task:"person_following",dt:.14,target_speed:85,crowd:cfg.crowd,
             radius_cm:35,goal:cfg.navigation.goal,yaw_offset:0,fov:90,...opts}
    ticks=0; collision=false
    camera.fov=2*Math.atan(Math.tan(rad(options.fov/2))/camera.aspect)*180/Math.PI
    camera.updateProjectionMatrix()
    for (const m of objects.splice(fixed)) {
      m.geometry.dispose(); m.userData.mask.dispose(); m.material.dispose()
    }
    for (const o of people.splice(0)) scene.remove(o.group)
    const [a,b]=cfg.safe_start
    actor={p:[...a],yaw:cfg.heading+options.yaw_offset}
    if (options.task==="person_following") person("target",b,cfg.heading,options.target_speed)
    options.crowd.forEach((p,i)=>person("ped"+i,p.position,p.heading,p.speed))
    // Seed controls illumination only. State advance never depends on display FPS.
    sun.intensity=(academy ? 2.02 : 1.75)+((Math.imul(seed,1664525)+1013904223)>>>0)/4294967296
    return observe()
  }
  function step(action) {
    collision=false
    const n=Math.max(1,Math.ceil(Math.abs(action.speed)*options.dt/5))
    for(let i=0;i<n;i++) {
      const dt=options.dt/n
      for (const o of people) o.p=advance(o.p,o.yaw,o.speed*dt)
      actor.yaw+=action.turn*dt
      const p=advance(actor.p,actor.yaw,action.speed*dt)
      p[2]+=(action.climb||0)*dt
      if (p[2]<20 || blocked(p)) collision=true
      else actor.p=p
    }
    ticks++
    return observe()
  }
  window.vibezoo={reset,step,observe}
  if (academy) {
    academy.tour()
    return
  }
  reset(42)
  window.onkeydown = e => {
    if (e.key==="r") reset(42)
    const move={ArrowUp:[95,0],ArrowDown:[-95,0],ArrowLeft:[0,-60],ArrowRight:[0,60]}[e.key]
    if (move) step({speed:move[0],turn:move[1]})
  }
})()
