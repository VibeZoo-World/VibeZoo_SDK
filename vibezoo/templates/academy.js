// Generated GLB projects and the fixed-step VibeZoo observation bridge.
// This decoder only handles the tightly-packed GLB subset made by academy_mesh.py.
window.VZAcademy = (() => {
  let g, stopTour = () => {}
  const clamp=(n,a,b)=>Math.max(a,Math.min(n,b)), rad=Math.PI/180
  const byId = id => document.getElementById(id)
  async function readScene(){
    if(window.VZEmbedded){
      const binary=atob(window.VZEmbedded.model)
      const data=new Uint8Array(binary.length)
      for(let i=0;i<data.length;i++)data[i]=binary.charCodeAt(i)
      return data.buffer
    }
    const response=await fetch('level.glb')
    if(!response.ok)throw Error('Model unavailable')
    return response.arrayBuffer()
  }
  async function populate(state){
    g=state
    const {T,renderer,scene,hemisphere,sun,objects}=state
    const data=await readScene()
    const view=new DataView(data), headerSize=view.getUint32(12,true)
    if(view.getUint32(0,true)!==0x46546c67||view.getUint32(4,true)!==2||view.getUint32(8,true)!==data.byteLength||
       view.getUint32(16,true)!==0x4e4f534a||view.getUint32(24+headerSize,true)!==0x004e4942)throw Error('Invalid scene')
    const gltf=JSON.parse(new TextDecoder().decode(new Uint8Array(data,20,headerSize)))
    const start=28+headerSize
    const textures=await Promise.all(gltf.images.map(async item=>{
      const ref=gltf.bufferViews[item.bufferView]
      const bytes=new Uint8Array(data,start+ref.byteOffset,ref.byteLength)
      const url=URL.createObjectURL(new Blob([bytes],{type:item.mimeType}))
      try{
        const tex=await new T.TextureLoader().loadAsync(url)
        tex.flipY=false
        tex.wrapS=tex.wrapT=T.RepeatWrapping
        tex.colorSpace=T.SRGBColorSpace
        tex.anisotropy=Math.min(6,renderer.capabilities.getMaxAnisotropy())
        return tex
      }finally{URL.revokeObjectURL(url)}
    }))
    const materials=gltf.materials.map(item=>{
      const pbr=item.pbrMetallicRoughness
      const map=pbr.baseColorTexture?textures[gltf.textures[pbr.baseColorTexture.index].source]:null
      const color=new T.Color().fromArray(pbr.baseColorFactor)
      const aoMap=item.occlusionTexture?textures[gltf.textures[item.occlusionTexture.index].source]:null
      if(aoMap){aoMap.channel=1;aoMap.colorSpace=T.NoColorSpace}
      return new T.MeshStandardMaterial({name:item.name,map,color,aoMap,vertexColors:true,
        roughness:pbr.roughnessFactor,metalness:pbr.metallicFactor,
        side:item.doubleSided?T.DoubleSide:T.FrontSide,
        alphaTest:item.alphaCutoff||0,emissive:new T.Color().fromArray(item.emissiveFactor||[0,0,0])})
    })
    function values(i){
      const a=gltf.accessors[i],b=gltf.bufferViews[a.bufferView]
      const Ctor=({5121:Uint8Array,5123:Uint16Array,5125:Uint32Array,5126:Float32Array})[a.componentType]
      return new Ctor(data,start+b.byteOffset,b.byteLength/Ctor.BYTES_PER_ELEMENT)
    }
    // Preserve named structures in the GLB. Batch the in-memory scene by
    // material to limit draw calls on phones and software renderers.
    const batches=materials.map(()=>[])
    for(const mesh of gltf.meshes)for(const part of mesh.primitives)batches[part.material].push(part)
    for(const [i,parts] of batches.entries()){
      const geo=new T.BufferGeometry(),mat=materials[i]
      for(const [name,semantic,width] of [['position','POSITION',3],['normal','NORMAL',3],['color','COLOR_0',4],['uv','TEXCOORD_0',2],['uv1','TEXCOORD_1',2]]){
        if((name==='uv'&&!mat.map)||(name==='uv1'&&!mat.aoMap))continue
        const arrays=parts.map(p=>values(p.attributes[semantic]))
        const array=new (arrays[0].constructor)(arrays.reduce((n,a)=>n+a.length,0))
        let k=0
        for(const a of arrays){array.set(a,k);k+=a.length}
        geo.setAttribute(name,new T.BufferAttribute(array,width,name==='color'))
      }
      const indices=new Uint32Array(parts.reduce((n,p)=>n+gltf.accessors[p.indices].count,0))
      let at=0,offset=0
      for(const p of parts){
        for(const index of values(p.indices))indices[at++]=index+offset
        offset+=gltf.accessors[p.attributes.POSITION].count
      }
      geo.setIndex(new T.BufferAttribute(indices,1))
      const object=new T.Mesh(geo,mat)
      object.scale.setScalar(100)
      object.name=mat.name
      object.castShadow=!['paving','fallen','lawn','path','park','skylight'].includes(mat.name)
      object.receiveShadow=true
      object.userData.visible=mat
      object.userData.mask=new T.MeshBasicMaterial({color:0,map:mat.alphaTest?mat.map:null,
        side:mat.side,alphaTest:mat.alphaTest,fog:false,toneMapped:false})
      scene.add(object)
      objects.push(object)
    }
    renderer.shadowMap.enabled=true
    renderer.shadowMap.type=T.PCFSoftShadowMap
    renderer.shadowMap.autoUpdate=false
    renderer.shadowMap.needsUpdate=true
    renderer.toneMapping=T.ACESFilmicToneMapping
    renderer.toneMappingExposure=1.03
    sun.castShadow=true
    sun.color.set(0xffdfb2)
    sun.intensity=2.82
    if(state.cfg.merchants)sun.position.set(-1370,3640,430)
    else sun.position.set(-2340,3150,1150)
    sun.target.position.set(0,0,-1090)
    scene.add(sun.target)
    Object.assign(sun.shadow.camera,{left:-2500,right:2500,bottom:-2550,top:2550,near:100,far:8100})
    sun.shadow.camera.updateProjectionMatrix()
    sun.shadow.mapSize.set(2048,2048)
    sun.shadow.bias=-.00024
    sun.shadow.normalBias=1.45
    hemisphere.color.set(0xfff9ed)
    hemisphere.groundColor.set(0xd5c3a4)
    hemisphere.intensity=state.cfg.merchants?1.98:1.58
    scene.fog=new T.FogExp2(0xd9ddcf,.000095)
    const dome=new T.SphereGeometry(10000,32,28)
    const rgb=[],p=dome.attributes.position
    for(let i=0;i<p.count;i++){
      const low=new T.Color(0xffedcd),high=new T.Color(0x6ba4cf)
      const value=low.lerp(high,clamp((p.getY(i)/10000)*2.4+.16,0,1))
      rgb.push(value.r,value.g,value.b)
    }
    dome.setAttribute('color',new T.Float32BufferAttribute(rgb,3))
    const sky=new T.Mesh(dome,new T.MeshBasicMaterial({vertexColors:true,side:T.BackSide,fog:false,
      depthWrite:false,toneMapped:false}))
    sky.name='Sky';sky.renderOrder=-1
    sky.userData.visible=sky.material
    sky.userData.mask=new T.MeshBasicMaterial({color:0,side:T.BackSide,fog:false,depthWrite:false})
    objects.push(sky);scene.add(sky)
  }
  // Articulated figure, in centimetres. Limb phases come from elapsed
  // simulation time, so observing twice never advances the walk cycle.
  function person({group,n,T,mesh}){
    const coat=[0xb6371a,0x2c6473,0x4c5737][(n-1)%3]
    const skin=0xc68b62,hair=0x2f221e,denim=0x263342,shoe=0x352d29
    function joint(parent,x,y,z){
      const o=new T.Group()
      o.position.set(x,y,z)
      parent.add(o)
      return o
    }
    function part(parent,geo,c,x,y,z){
      const m=mesh(parent,geo,c,-z,x,y,n)
      m.userData.mask.fog=false
      m.userData.mask.toneMapped=false
      return m
    }
    function oval(parent,c,x,y,z,w,h,d){
      const m=part(parent,new T.SphereGeometry(1,14,10),c,x,y,z)
      m.scale.set(w,h,d)
      return m
    }
    function limb(parent,c,r,len,y){
      return part(parent,new T.CapsuleGeometry(r,len-2*r,4,10),c,0,y,0)
    }
    const hips=joint(group,0,0,0)
    const shoulders=joint(hips,0,42,-2)
    oval(hips,denim,0,.5,0,17.5,11,11)
    const body=part(hips,new T.CylinderGeometry(20.5,17.8,43,16),coat,0,24,-1)
    body.scale.z=.6
    oval(shoulders,coat,0,2,.5,21,7,11)
    oval(shoulders,skin,0,11,0,6,9,6)
    oval(shoulders,skin,0,22,-2,9.3,12.3,10.3)
    oval(shoulders,hair,0,26,0,10,10.5,10.7)
    oval(shoulders,hair,0,21,4.5,8.7,8.7,6.8)
    oval(shoulders,0x872e1a,0,8,0,12,4,9)
    oval(shoulders,0x633e2c,0,-13,13,14,18,7.5)
    oval(shoulders,0x835e45,0,-18,18,11,7,3)
    const legs=[]
    for(const s of [-1,1]){
      const thigh=joint(hips,9*s,0,0),shin=joint(thigh,0,-40,0)
      limb(thigh,denim,8.4,52,-20)
      limb(shin,denim,6.3,46,-19)
      const ankle=joint(shin,0,-39,0)
      oval(ankle,shoe,0,-1.8,-5,6.2,5.1,12.7)
      oval(ankle,0xaba699,0,-5.6,-5,6.1,1.4,13)
      const arm=joint(shoulders,20*s,0,0),elbow=joint(arm,0,-27,0)
      limb(arm,coat,6.7,38,-13)
      limb(elbow,coat,5.7,30,-11)
      oval(elbow,skin,0,-28,0,4.1,7,4.6)
      arm.rotation.z=s*.08
      oval(shoulders,0x704a34,s*12,-7,-8,2.3,15,2.8)
      legs.push({s,thigh,shin,ankle,arm,elbow})
    }
    return (t,speed)=>{
      const stride=clamp(Math.abs(speed)/100,0,1.42)
      const phase=t*speed*Math.PI/61+(n-1)*1.69
      let reach=0
      for(const {s,thigh,shin,ankle,arm,elbow} of legs){
        const front=s*Math.sin(phase),swing=Math.max(0,s*Math.cos(phase))
        const angle=stride*(.33*front+.24*swing)
        thigh.rotation.x=angle
        const bend=shin.rotation.x=-.58*stride*swing
        ankle.rotation.x=-angle-bend-.18*swing*stride
        reach=Math.max(reach,40*Math.cos(angle)+39*Math.cos(angle+bend))
        arm.rotation.x=-.27*front*stride-.08
        elbow.rotation.x=.32-.12*front*stride
      }
      hips.position.y=reach-79
      shoulders.rotation.y=.11*Math.sin(phase)*stride
    }
  }
  function prepareTask(){
    stopTour()
    stopTour=()=>{}
    document.body.classList.add('task')
    const {camera,renderer}=g
    camera.aspect=16/9
    renderer.setPixelRatio(1)
    renderer.setSize(512,288,false)
  }
  function tour(){
    const {renderer,camera,canvas,scene,cfg}=g
    const aborter=new AbortController(),on=(el,type,fn,opts={})=>{
      el.addEventListener(type,fn,{...opts,signal:aborter.signal})
    }
    let raf=0,changed=true,last=0,angle=0,tilt=0,index=0,zoom=1,drag=null,stick=null
    const keys=new Set(),pad=byId('pad'),knob=pad.firstElementChild
    const views=byId('views')
    const en=new URLSearchParams(location.search).get('lang')==='en'
    const label=(zh,english)=>en?english:zh
    const viewNames=cfg.views.map((v,i)=>label(v.name_zh||['钟楼','西廊','银杏道','全院'][i],v.name))
    document.documentElement.lang=label('zh-CN','en')
    document.title=label(cfg.name_zh||'银杏书院',cfg.name)+' · VibeZoo'
    for(const el of document.querySelectorAll('[data-en]'))if(en)el.textContent=el.dataset.en
    byId('edition').textContent=cfg.merchants?label('晨市','Morning'):
      cfg.season==='autumn'?label('深秋','Late autumn'):label('盛夏','Midsummer')
    byId('seed').textContent=String(cfg.layout_seed)
    byId('locale').href=en?'?lang=zh':'?lang=en'
    byId('home').setAttribute('aria-label',label('复位','Reset'))
    byId('hide').setAttribute('aria-label',label('显示或隐藏控件','Toggle controls'))
    canvas.setAttribute('aria-label',label('拖动环视，WASD 移动','Drag to look around, WASD to walk'))
    pad.setAttribute('aria-label',label('拖动行走','Drag to walk'))
    views.setAttribute('aria-label',label('切换视角','Camera positions'))
    const buttons=cfg.views.map((v,i)=>{
      const button=document.createElement('button')
      button.type='button'
      const num=document.createElement('span')
      num.textContent=String(i+1).padStart(2,'0')
      button.append(num,document.createTextNode(viewNames[i]))
      views.append(button)
      on(button,'click',()=>go(i))
      return button
    })
    function mark(i){
      index=i
      buttons.forEach((b,j)=>b.setAttribute('aria-pressed',String(i===j)))
    }
    function projection(){
      camera.fov=clamp(55/Math.min(1,Math.sqrt(camera.aspect/.98)),48,82)/zoom
      camera.updateProjectionMatrix()
    }
    function go(i){
      const {eye,look}=cfg.views[i]
      camera.position.fromArray(eye).multiplyScalar(100)
      const [x,y,z]=look.map((v,j)=>v-eye[j])
      angle=Math.atan2(x,-z)
      tilt=Math.atan2(y,Math.hypot(x,z))
      zoom=1
      mark(i)
      projection()
      request()
    }
    function resize(){
      const width=canvas.clientWidth||512,height=canvas.clientHeight||288
      const ratio=Math.min(window.devicePixelRatio||1.0,Math.sqrt(2073600/(width*height)))
      renderer.setSize(Math.round(width*ratio),Math.round(height*ratio),false)
      camera.aspect=width/height
      projection()
      request()
    }
    function request(){
      changed=true
      if(!raf)raf=requestAnimationFrame(draw)
    }
    function clear(x,z){
      return !cfg.walls_cm.some(([a,b,c,d])=>-z>=a-35&&-z<=c+35&&x>=b-35&&x<=d+35)
    }
    function move(forward,right,dt){
      if(camera.position.y>300)go(0)
      if(index>=0)mark(-1)
      const d=dt*190/Math.max(1,Math.hypot(forward,right)),s=Math.sin(angle),c=Math.cos(angle)
      const dx=d*(s*forward+c*right),dz=d*(-c*forward+s*right)
      const pos=camera.position
      if(clear(pos.x+dx,pos.z))pos.x+=dx
      if(clear(pos.x,pos.z+dz))pos.z+=dz
    }
    function draw(t){
      raf=0
      const dt=Math.min(.045,Math.max(.001,(t-last)*.001||.016))
      last=t
      const key=(a,b)=>+(keys.has(a)||keys.has(b))
      const f=key('KeyW','ArrowUp')-key('KeyS','ArrowDown')-(stick?.y||0)
      const r=key('KeyD','ArrowRight')-key('KeyA','ArrowLeft')+(stick?.x||0)
      if(f||r){move(f,r,dt);changed=true}
      if(changed){
        camera.rotation.set(tilt,-angle,0,'YXZ')
        renderer.render(scene,camera)
        changed=false
        if(!document.body.classList.contains('ready'))document.body.classList.add('ready')
      }
      if((f||r)&&!raf)raf=requestAnimationFrame(draw)
    }
    on(window,'keydown',e=>{
      if(e.altKey||e.metaKey||e.ctrlKey)return
      if(['KeyW','KeyS','KeyA','KeyD','ArrowLeft','ArrowRight','ArrowDown','ArrowUp'].includes(e.code)){
        e.preventDefault()
        keys.add(e.code);request()
      }else if(e.code==='Home'||e.code==='KeyR'){
        e.preventDefault();go(0)
      }else if(/^Digit[1-4]$/.test(e.code)){go(Number(e.code.slice(-1))-1)}
    })
    on(window,'keyup',e=>keys.delete(e.code))
    on(canvas,'pointerdown',e=>{
      if(drag||e.button!==0)return
      canvas.setPointerCapture(e.pointerId)
      drag={id:e.pointerId,x:e.clientX,y:e.clientY}
    })
    on(canvas,'pointermove',e=>{
      if(e.pointerId!==drag?.id)return
      const k=1.27/Math.max(290,canvas.clientHeight)/zoom
      angle-=(e.clientX-drag.x)*k
      tilt=clamp(tilt+(e.clientY-drag.y)*k,-1.38,1.38)
      drag.x=e.clientX;drag.y=e.clientY
      request()
    })
    on(canvas,'lostpointercapture',()=>{drag=null})
    on(canvas,'wheel',e=>{
      e.preventDefault()
      zoom=clamp(zoom*Math.exp(-e.deltaY*.001),.88,2.8)
      projection();request()
    },{passive:false})
    function steer(e){
      if(stick?.id!==e.pointerId)return
      const box=pad.getBoundingClientRect(),radius=box.width*.32
      const x=e.clientX-box.x-box.width/2,y=e.clientY-box.y-box.height/2
      const d=Math.max(radius,Math.hypot(x,y))
      stick.x=x/d;stick.y=y/d
      knob.style.transform='translate('+stick.x*radius+'px,'+stick.y*radius+'px)'
      request()
    }
    function release(){
      stick=null
      knob.style.transform=''
    }
    on(pad,'pointerdown',e=>{
      if(stick||e.button!==0)return
      pad.setPointerCapture(e.pointerId)
      stick={id:e.pointerId}
      steer(e)
      // A touch tap can begin and end between animation frames.
      if(Math.hypot(stick.x,stick.y)>.1)move(-stick.y,stick.x,.04)
    })
    on(pad,'pointermove',steer)
    on(pad,'lostpointercapture',release)
    on(window,'blur',()=>{keys.clear();drag=null;release()})
    on(window,'resize',resize)
    on(byId('home'),'click',()=>go(0))
    on(byId('hide'),'click',e=>{
      e.currentTarget.setAttribute('aria-pressed',String(document.body.classList.toggle('clean')))
    })
    stopTour=()=>{
      aborter.abort()
      if(raf)cancelAnimationFrame(raf)
      keys.clear();drag=null;release()
    }
    resize()
    go(0)
  }
  return {populate,person,prepareTask,tour,pitch:-.069}
})()
