"""蛋白按行、成分按列。色标只用于显示，评分与位点判定仍取归档。"""
from html import escape
from math import ceil, floor, isfinite
from pathlib import Path
from unicodedata import east_asian_width
import os
import re

from contracts import require

VERSION = 'A06.protein_rows.1'
INK, MUTED, NA = '#193448', '#475F74', '#D6D6D6'
PIVOT = -8.0
BLUE, SKY, PINK, RED = '#144D97', '#77BBED', '#FF9997', '#B01131'


def identifiers(row):
    """仅使用本对象已记录的稳定编号；不从内部 CHEM 编号猜测 CID。"""
    value = row.get('cid') or row.get('pubchem_cid') or ''
    match = re.fullmatch(r'(?:CID\s*[:：]?\s*)?([1-9]\d*)', str(value).strip(), re.I)
    return 'CID' + match[1] if match else ''


def protein_info(row):
    sources=[row]+[row[k] for k in ('accepted','site_selection') if isinstance(row.get(k),dict)]
    codes={str(src[k]).strip() for src in sources for k in ('uniprot','uniprot_id','uniprot_accession') if src.get(k)}
    return (next(iter(codes)) if len(codes)==1 else '',
            row.get('group_zh') or row.get('protein_group') or row.get('role_zh') or '')


def annotated_targets(targets, evidence):
    """只用同批审核表中唯一对应的 UniProt，缺失或冲突都不猜。 """
    lookup={}
    for item in [*targets,*evidence]:
        code=protein_info(item)[0]
        if code and item.get('target_id'):
            lookup.setdefault(item['target_id'],set()).add(code)
    return [dict(row,uniprot=next(iter(lookup[row['target_id']])))
            if len(lookup.get(row['target_id'],()))==1 else row for row in targets]


def limits(values):
    valid = [v for v in values if v is not None]
    require(all(type(v) in (int, float) and isfinite(v) for v in valid), '热图评分必须是有限数值')
    if not valid:
        return None, None
    return floor(min(valid)*10)/10, ceil(max(valid)*10)/10


def shade(value, lo, hi):
    """两侧分别插值；精确 −8.0 在红侧，显示舍入不参与分色。"""
    if value is None:
        return NA, '#434343'
    require(type(value) in (int, float) and isfinite(value) and lo is not None and lo <= value <= hi,
            '单元格超出同批评分范围')
    if value <= PIVOT:
        a, b, t = PINK, RED, (PIVOT-value)/(PIVOT-lo or 1)
    else:
        a, b, t = SKY, BLUE, (value-PIVOT)/(hi-PIVOT)
    rgb = [round(int(a[i:i+2],16)*(1-t)+int(b[i:i+2],16)*t) for i in (1,3,5)]
    return '#%02X%02X%02X' % tuple(rgb), '#FFFFFF' if t >= .60 else '#0C2134'


def _lines(value, width):
    """按字宽分行，长英文原名不截断。"""
    lines, line, size = [], '', 0
    for ch in str(value):
        inc = 1 if east_asian_width(ch) in 'WF' or ch in 'MW@%' else .64
        if size+inc>width or ch=='\n':
            if line: lines.append(line)
            line, size = '', 0
        if ch!='\n':
            line += ch
            size += inc
    return lines + ([line] if line else [])


def packet_part(packet):
    cs, rs = packet['compounds'], packet['receptors']
    pairs = {(p['compound_id'],p['target_id']):p for p in packet['pairs']}
    require(len(pairs)==len(packet['pairs'])==len(cs)*len(rs) and
            set(pairs)=={(c['compound_id'],r['target_id']) for c in cs for r in rs}, '评分矩阵身份不完整')
    return dict(rows=cs, columns=rs, cells=[[pairs[c['compound_id'],r['target_id']] for r in rs] for c in cs])


def figure(part, bounds=None):
    """生成 SVG、光栅和打印共用的坐标。相邻同组才绘括号，不重排对象。"""
    cs, rs, cells = part['rows'], part['columns'], part['cells']
    require(cs and rs and len(cells)==len(cs) and all(len(line)==len(rs) for line in cells), '热图行列不完整')
    lo, hi = limits(bounds if bounds is not None else [r['score'] for line in cells for r in line])
    names = [str(c.get('name_zh') or c.get('name') or c.get('label') or c.get('name_en') or c['compound_id']) for c in cs]
    symbols = [str(r.get('symbol') or r.get('label') or r['target_id']) for r in rs]
    ids = [identifiers(c) or (c['compound_id'] if names.count(n)>1 else '') for c,n in zip(cs,names)]
    info = [protein_info(r) for r in rs]
    col = max(90, min(176,max(len(n) for n in names)*7),max(map(len,ids))*7+10)
    col = min(240,col)
    labels = [_lines(n,(col-14)/13) for n in names]
    groups = [str(g) for u,g in info]
    gutter = (max(104,max(map(len,groups))*14+16)+30) if any(groups) else 0
    accessions=[u or (rs[k]['target_id'] if symbols.count(symbols[k])>1 else '') for k,(u,g) in enumerate(info)]
    left = gutter+max(92, max(len(s)*10+15 for s in symbols),max(len(str(u))*8+15 for u in accessions))
    top = max(1,max(map(len,labels)))*16+16+(16 if any(ids) else 0)
    right = left+col*len(cs)
    y = top
    items = []
    def text(x,y,label,size=13,ink=INK,bold=False,anchor='middle'):
        items.append(('text', x,y,str(label),size,ink,bold,anchor))
    for j,(lines,cid) in enumerate(zip(labels,ids)):
        x = left+col*j+(col-2)/2
        end = top-(13 if any(ids) else 0)-14
        for k,line in enumerate(reversed(lines)):
            text(x,end-16*k,line)
        if cid: text(x,top-12,cid,min(11,(col-4)/max(1,len(cid)*.68)),MUTED)
    for i,(r,symbol) in enumerate(zip(rs,symbols)):
        if i and groups[i]!=groups[i-1]: y+=6
        if not i or groups[i]!=groups[i-1]: start=y
        accession = accessions[i]
        text(gutter+5,y+(21 if accession else 29),symbol,14,INK,True,'start')
        if accession:text(gutter+5,y+39,accession,11,MUTED,False,'start')
        for j,c in enumerate(cs):
            cell = cells[j][i]
            require(cell.get('target_id',r['target_id'])==r['target_id'] and
                    cell.get('compound_id',c['compound_id'])==c['compound_id'], '热图身份与评分不符')
            score = cell['score']
            fill, fg = shade(score,lo,hi)
            x = left+j*col
            items.append(('cell',x,y,col-2,48,fill,cell))
            text(x+(col-2)/2,y+29,'NA' if score is None else f'{score:.3f}',14,fg,True)
            if cell.get('display_grade') and cell['display_grade']!='NA':
                text(x+col-6,y+12,cell['display_grade'],10,fg,False,'end')
        if groups[i] and (i==len(rs)-1 or groups[i+1]!=groups[i]):
            items.append(('brace',gutter-12,start+1,y+47))
            text(gutter-43,(start+y+48)/2+5,groups[i],13,INK,True,'end')
        y+=50
    x = right+22
    h = min(222,max(84,y-top-90))
    sy = top+max(30,(y-top-h-30)//2)
    text(x,sy-16,'Vina 评分',12,INK,True,'start')
    if lo is not None:
        # 跨 −8 时色条两段等高；单侧或恒值不伪造另一侧数据。
        bands = ([(BLUE,SKY),(PINK,RED)] if lo<=PIVOT<hi and lo<PIVOT else
                 [(shade(hi,lo,hi)[0],shade(lo,lo,hi)[0])])
        if lo==PIVOT<hi: bands=[(BLUE,SKY),(PINK,PINK)]
        for k,(a,b) in enumerate(bands):
            items.append(('bar',x,sy+h*k/len(bands),16,h/len(bands),a,b))
        text(x+23,sy+4,f'{hi:.1f}',12,INK,False,'start')
        if len(bands)==2:text(x+23,sy+h/2+4,'-8.0',12,INK,True,'start')
        if lo!=hi and not (len(bands)==2 and lo==PIVOT):text(x+23,sy+h+4,f'{lo:.1f}',12,INK,False,'start')
        sy+=h
    text(x,sy+22,'kcal/mol',11,INK,False,'start')
    items.append(('cell',x,sy+36,17,16,NA,None))
    text(x+24,sy+49,'NA',11,'#434343',True,'start')
    return x+86, max(y+12,sy+65), items


def svg(graph, notes=''):
    """文字保持可编辑，原始分值、NA 原因和说明可在 SVG 内核对。"""
    w,h,items = graph
    if not any(i[0]=='bar' for i in items):notes+=' 本批无可用评分，全部为NA'
    parts=[f'<svg xmlns="http://www.w3.org/2000/svg" data-template="{VERSION}" width="{w}" height="{h}" viewBox="0 0 {w} {h}" font-family="Arial,Microsoft YaHei,sans-serif">',
           f'<desc>{escape(notes)}</desc><rect width="100%" height="100%" fill="white"/>']
    for num,(kind,x,y,*p) in enumerate(items):
        if kind=='text':
            label,size,fg,bold,anchor=p
            parts.append(f'<text x="{x}" y="{y}" text-anchor="{anchor}" fill="{fg}" font-size="{size}" font-weight="{700 if bold else 400}">{escape(label)}</text>')
        elif kind=='cell':
            width,height,fill,cell=p
            title=''
            if cell is not None:
                detail = cell.get('reason_zh') if cell['score'] is None else str(cell['score'])+' kcal/mol'
                title='<title>'+escape(str(detail or 'NA'))+'</title>'
            parts.append(f'<rect x="{x}" y="{y}" width="{width}" height="{height}" fill="{fill}">{title}</rect>')
        elif kind=='brace':
            end=p[0]; m=(y+end)/2
            parts.append(f'<path d="M{x+9} {y} Q{x} {y} {x} {y+10} V{m-9} Q{x} {m} {x-9} {m} Q{x} {m} {x} {m+9} V{end-10} Q{x} {end} {x+9} {end}" stroke="{INK}" stroke-width="1.6" fill="none"/>')
        else:
            width,height,a,b=p
            parts.append(f'<defs><linearGradient id="vina{num}" x2="0%" y2="100%"><stop stop-color="{a}"/><stop offset="1" stop-color="{b}"/></linearGradient></defs><rect x="{x}" y="{y}" width="{width}" height="{height}" fill="url(#vina{num})"/>')
    return ''.join(parts)+'</svg>'


def pixel_scale(w,h):
    return 3 if w*h<6000000 else 2 if w*h<18000000 else 1


def png(graph,path,font_path=None):
    """与 SVG 共用每个格子的文字、颜色和位置。"""
    from PIL import Image, ImageDraw, ImageFont, ImageColor
    w,h,items=graph
    font=Path(font_path or Path(os.environ.get('WINDIR','C:/Windows'))/'Fonts/msyh.ttc')
    if not font.is_file():
        from matplotlib import font_manager
        font=Path(font_manager.findfont('DejaVu Sans'))
    scale=pixel_scale(w,h)
    image=Image.new('RGB',(w*scale,h*scale),'white')
    draw=ImageDraw.Draw(image)
    fonts={}
    def px(v):return round(v*scale)
    for kind,x,y,*p in items:
        if kind=='text':
            label,size,fg,bold,anchor=p
            if size not in fonts:fonts[size]=ImageFont.truetype(str(font),px(size))
            draw.text((px(x),px(y)),label,font=fonts[size],fill=fg,stroke_width=int(bold and scale>=2),
                      anchor={'start':'ls','middle':'ms','end':'rs'}[anchor])
        elif kind=='cell':
            width,height,fill,_=p
            draw.rectangle((px(x),px(y),px(x+width)-1,px(y+height)-1),fill=fill)
        elif kind=='brace':
            end=p[0];m=(end+y)/2
            pts=[(9,y),(3,y+2),(0,y+9),(0,m-7),(-2,m-2),(-9,m),(-2,m+2),(0,m+7),(0,end-9),(3,end-2),(9,end)]
            draw.line([(px(x+i),px(j)) for i,j in pts],fill=INK,width=px(1.6),joint='curve')
        else:
            width,height,a,b=p
            start,end=ImageColor.getrgb(a),ImageColor.getrgb(b)
            for j in range(px(height)):
                t=j/max(1,px(height)-1)
                shade_rgb=tuple(round(i*(1-t)+k*t) for i,k in zip(start,end))
                draw.line((px(x),px(y)+j,px(x+width)-1,px(y)+j),fill=shade_rgb)
    image.save(path,dpi=(96*scale,96*scale))

def description(view,full):
    part=view['table' if full else 'heatmap']
    labels=[str(row.get('name_zh') or row.get('name') or row.get('label',''))+' '+str(row.get('name_scope_note_zh','')) for row in part['rows']]
    bounds=view.get('score_range') or []
    span=' '.join(f'{s:.4g}' for s in bounds if s is not None)
    return span+f" {len(part['rows'])}×{len(part['columns'])}（成分×蛋白） "+' '.join(labels)


def view_graph(view,full=False):
    return figure(view['table' if full else 'heatmap'],view['score_range'])


def matches(raw,view,full,legacy):
    """按归档图上的模板标识重绘，再逐字节核对。旧图仍走原验证。"""
    if f'data-template="{VERSION}"'.encode() in raw[:180]:
        return raw==svg(view_graph(view,full),description(view,full)).encode('utf-8')
    return raw==legacy(view,full=full).encode('utf-8')


def export_view(view,directory,font_path=None,bilingual=False):
    from .matrix_exports import validate_matrix
    validate_matrix(view)
    folder=Path(directory)
    folder.mkdir(parents=True,exist_ok=True)
    stem=folder/('A06_01_中英重点结合能热图' if bilingual else 'A06_01_重点结合能热图')
    paths={key:stem.with_suffix('.'+key) for key in ('png','svg')}
    require(not any(p.exists() for p in paths.values()),'不可覆盖旧图件')
    graph=view_graph(view)
    png(graph,paths['png'],font_path)
    paths['svg'].write_text(svg(graph,description(view,False)),encoding='utf8')
    return paths


def pages(packet,folder,cols=20,rows=8):
    """沿用报告原分页和全批色标，页内按蛋白行排版。"""
    part=packet_part(packet)
    bounds=limits(p['score'] for p in packet['pairs'])
    folder=Path(folder)
    folder.mkdir(parents=True,exist_ok=True)
    result=[]
    for j in range(0,len(part['rows']),cols):
        for i in range(0,len(part['columns']),rows):
            page=dict(rows=part['rows'][j:j+cols],columns=part['columns'][i:i+rows],
                      cells=[line[i:i+rows] for line in part['cells'][j:j+cols]])
            graph=figure(page,bounds)
            paths={ext:folder/f'scores_{j+1}_{i+1}.{ext}' for ext in ('png','svg')}
            require(not any(p.exists() for p in paths.values()),'不可覆盖旧图件')
            png(graph,paths['png'])
            paths['svg'].write_text(svg(graph,description({'heatmap':page},False)),encoding='utf8')
            result.append((paths,'对接评分（kcal/mol）。行是蛋白，列是成分。灰色 NA 表示没有可用评分。'))
    return result
