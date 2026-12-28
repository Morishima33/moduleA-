// A06.protein_rows.1。只负责排版，按稳定 ID 取格，分组沿用本批顺序。
import {useRef,useId} from 'react';

type Axis={id:string; name:string; code?:string; group?:string};
type Cell={score:number|null; note?:string; grade?:string; pick?:()=>void};
type Props={
  compounds:Axis[]; proteins:Axis[]; cell:(compound:string,target:string)=>Cell|undefined;
  label:string; range?:Array<number|null>|null; download?:boolean;
};

const ink='#193448', muted='#475F74', grey='#D6D6D6';
const blue='#144D97', sky='#77BBED', pink='#FF9997', red='#B01131';

function shade(score:number|null,lo:number,hi:number){
  if(score==null)return [grey,'#434343'];
  const warm=score<=-8;
  const t=Math.min(1,Math.max(0,warm?(-8-score)/(-8-lo||1):(score+8)/(hi+8||1)));
  const [a,b]=warm?[pink,red]:[sky,blue];
  const rgb=[1,3,5].map(i=>Math.round(parseInt(a.slice(i,i+2),16)*(1-t)+parseInt(b.slice(i,i+2),16)*t));
  return ['rgb('+rgb.join(',')+')',t>=.6?'#FFFFFF':'#0C2134'];
}

function wrap(s:string,width:number){
  const lines:string[]=[];
  let line='',size=0;
  for(const ch of s){
    const next=/[^\x00-\x7f]|[MW@%]/.test(ch)?1:.64;
    if(size+next>width || ch==='\n'){
      if(line)lines.push(line);
      line='';size=0;
    }
    if(ch!=='\n'){line+=ch;size+=next;}
  }
  return line?[...lines,line]:lines;
}

export default function ProteinHeatmap({compounds,proteins,cell,label,range,download}:Props){
  const uid='vina'+useId().replace(/:/g,'');
  const ref=useRef<SVGSVGElement>(null);
  if(!compounds.length||!proteins.length)return null;
  const grid=proteins.map(p=>compounds.map(c=>cell(c.id,p.id)));
  const scores=range??grid.flat().map(v=>v?.score);
  let lo=Infinity,hi=-Infinity;
  for(const v of scores)if(v!=null && Number.isFinite(v)){lo=Math.min(v,lo);hi=Math.max(v,hi);}
  const valid=lo<=hi;
  lo=Math.floor(lo*10)/10;hi=Math.ceil(hi*10)/10;
  const code=(a:Axis,list:Axis[])=>a.code||(list.some(b=>b.id!==a.id && b.name===a.name)?a.id:'');
  const ids=compounds.map(c=>code(c,compounds));
  const cw=Math.min(240,Math.max(90,...compounds.map(c=>Math.min(176,c.name.length*7)),...ids.map(n=>n.length*7+10)));
  const lines=compounds.map(c=>wrap(c.name,(cw-14)/13));
  const top=Math.max(1,...lines.map(x=>x.length))*16+16+(ids.some(Boolean)?16:0);
  const gutter=proteins.some(p=>p.group)?Math.max(104,...proteins.map(p=>(p.group||'').length*14+16))+30:0;
  const left=gutter+Math.max(92,...proteins.map(p=>Math.max(p.name.length*10,code(p,proteins).length*8)+15));
  let bottom=top;
  const ys=proteins.map((p,i)=>{
    if(i && proteins[i-1].group!==p.group)bottom+=6;
    bottom+=50;return bottom-50;
  });
  const lx=left+cw*compounds.length+22;
  const height=Math.min(222,Math.max(84,bottom-top-90));
  const ly=top+Math.max(30,Math.floor((bottom-top-height-30)/2));
  const end=valid?ly+height:ly;
  const width=lx+86,h=Math.max(bottom+12,end+65);
  const split=lo<=-8&&hi>-8;
  const bands=valid?(split?[[blue,sky],[pink,lo===-8?pink:red]]:[[shade(hi,lo,hi)[0],shade(lo,lo,hi)[0]]]):[];
  function save(){
    if(!ref.current)return;
    const clone=ref.current.cloneNode(true) as SVGSVGElement;
    clone.querySelectorAll('[role="button"]').forEach(g=>{g.removeAttribute('role');g.removeAttribute('tabindex')});
    const a=document.createElement('a');
    a.href=URL.createObjectURL(new Blob([new XMLSerializer().serializeToString(clone)],{type:'image/svg+xml;charset=utf-8'}));
    a.download='A06_对接热图.svg';a.click();setTimeout(()=>URL.revokeObjectURL(a.href),1500);
  }
  return <div style={{minWidth:0,maxWidth:'100%'}}>
    {download&&<button type="button" className="link" onClick={save}>下载热图 SVG</button>}
    <div style={{overflow:'auto',maxHeight:'72vh',maxWidth:'100%'}}>
    <svg ref={ref} xmlns="http://www.w3.org/2000/svg" data-template="A06.protein_rows.1"
      aria-label={label} width={width} height={h} viewBox={`0 0 ${width} ${h}`}
      fontFamily="Arial,Microsoft YaHei,sans-serif" fontSize="13" fill={ink}>
      <rect width={width} height={h} fill="white"/>
      {compounds.map((c,j)=><g key={c.id} textAnchor="middle" transform={`translate(${left+cw*j+(cw-2)/2} 0)`}>
        <title>{c.name} · {c.id}</title>
        {lines[j].map((v,k)=><text key={k} y={top-(ids.some(Boolean)?13:0)-14-16*(lines[j].length-k-1)}>{v}</text>)}
        {ids[j]&&<text y={top-12} fontSize={Math.min(11,(cw-4)/Math.max(1,ids[j].length*.68))} fill={muted}>{ids[j]}</text>}
      </g>)}
      {proteins.map((p,i)=>{
        const y=ys[i],accession=code(p,proteins);
        let last=i;
        if(p.group && p.group!==proteins[i-1]?.group)while(proteins[last+1]?.group===p.group)last++;
        const by=ys[last]+47,mid=(y+1+by)/2,x=gutter-12;
        return <g key={p.id}>
          {p.group && p.group!==proteins[i-1]?.group && <>
            <text x={gutter-43} y={mid+5} textAnchor="end" fontWeight="bold">{p.group}</text>
            <path d={`M${x+9} ${y+1} Q${x} ${y+1} ${x} ${y+11} V${mid-9} Q${x} ${mid} ${x-9} ${mid} Q${x} ${mid} ${x} ${mid+9} V${by-10} Q${x} ${by} ${x+9} ${by}`} stroke={ink} strokeWidth={1.6} fill="none"/>
          </>}
          <text x={gutter+5} y={y+(accession?21:29)} fontWeight="bold" fontSize="14">{p.name}</text>
          {accession&&<text x={gutter+5} y={y+39} fill={muted} fontSize="11">{accession}</text>}
          {grid[i].map((item,j)=>{
            const x=left+cw*j;
            const [bg,fg]=item?shade(item.score,lo,hi):['#FFFFFF',muted];
            const value=!item?'—':item.score==null?'NA':item.score.toFixed(3);
            const title=[compounds[j].name,p.name,item?.score??value,item?.grade,item?.note].filter(x=>x!=null&&x!=='').join(' · ');
            return <g key={compounds[j].id} role={item?.pick?'button':undefined} tabIndex={item?.pick?0:undefined}
              aria-label={title} onClick={item?.pick} style={{cursor:item?.pick?'pointer':'default'}}
              onKeyDown={e=>{if(item?.pick && (e.key==='Enter'||e.key===' ')){e.preventDefault();item.pick();}}}>
              <title>{title}</title><rect x={x} y={y} width={cw-2} height={48} fill={bg}/>
              <text x={x+(cw-2)/2} y={y+29} textAnchor="middle" fontSize="14" fontWeight="bold" fill={fg}>{value}</text>
              {item?.grade&&item.grade!=='NA'&&<text x={x+cw-6} y={y+12} textAnchor="end" fontSize="10" fill={fg}>{item.grade}</text>}
            </g>;
          })}
        </g>;
      })}
      <g transform={`translate(${lx} 0)`} fontSize="12">
        <text y={ly-16} fontWeight="bold">Vina 评分</text>
        {bands.map(([a,b],k)=><g key={k}>
          <defs><linearGradient id={uid+k} x2="0%" y2="100%"><stop stopColor={a}/><stop offset="1" stopColor={b}/></linearGradient></defs>
          <rect y={ly+height*k/bands.length} width="16" height={height/bands.length} fill={'url(#'+uid+k+')'}/>
        </g>)}
        {valid&&<text x="23" y={ly+4}>{hi.toFixed(1)}</text>}
        {split&&<text x="23" y={ly+height/2+4} fontWeight="bold">-8.0</text>}
        {valid&&lo!==hi&&!(split&&lo===-8)&&<text x="23" y={end+4}>{lo.toFixed(1)}</text>}
        <text y={end+22} fontSize="11">kcal/mol</text>
        <rect y={end+36} width="17" height="16" fill={grey}/>
        <text x="24" y={end+49} fontWeight="bold" fontSize="11">NA</text>
      </g>
    </svg></div>
  </div>;
}
