function updateTimers(){

  const timers=document.querySelectorAll(".order-time");

  timers.forEach(el=>{

    const created=el.dataset.created;

    if(!created) return;

    const createdTime=new Date(created);
    const now=new Date();

    const diff=(now-createdTime)/1000;

    const remaining=300-diff;

    if(remaining>0){

      const m=Math.floor(remaining/60);
      const s=Math.floor(remaining%60);

      el.textContent=
        m.toString().padStart(2,"0")+
        ":"+
        s.toString().padStart(2,"0");

    }else{

      const overtime=Math.abs(remaining);

      const m=Math.floor(overtime/60);
      const s=Math.floor(overtime%60);

      el.textContent="🔥 "+
        m.toString().padStart(2,"0")+
        ":"+
        s.toString().padStart(2,"0");

      el.classList.add("overdue");

    }

  });

}

setInterval(updateTimers,1000);
updateTimers();