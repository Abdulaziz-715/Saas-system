const ding=new Audio("/static/ding.mp3");

let knownOrders=new Set();

async function checkOrders(){

  const r=await fetch("/api/kitchen/orders?rid="+window.__RID__);

  const data=await r.json();

  data.orders.forEach(o=>{

    if(!knownOrders.has(o.id)){

      ding.play().catch(()=>{});

      knownOrders.add(o.id);

    }

  });

}

setInterval(checkOrders,2000);
checkOrders();