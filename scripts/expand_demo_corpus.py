"""Create synthetic cross-product RAG fixtures; never overwrite differing source files."""
import json
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]

PROFILES=[
    dict(code='ALDIE',name='铝合金压铸壳体',slug='aluminum-diecast-housing',method='外观、尺寸、工业CT及气密检验',
         scope='仅适用于演示型号 AD-H01 铝合金压铸壳体。密封面、螺纹根部及承载筋定义为关键区，图样之外不得自行推定非关键区。',
         pores='非关键外观区的孤立气孔，仅在最大等效直径不大于 {limit} mm、孔间净距不小于孔径3倍、CT确认不连通且残余壁厚不小于2.0 mm、气密试验合格并满足图样时，可记录可接受。密封面、螺纹根部或承载筋上的气孔不适用该尺寸豁免；气密泄漏或连通孔为不合格。未标明区域、壁厚、连通性或气密结果时不得按直径单独放行。',
         old='2.0',new='1.5',scratch='非关键外观区划伤深度不大于0.10 mm、无裂纹且残余壁厚满足图样可记录；密封面划伤应复测气密与表面要求，不套用外观区限值。',
         repair='不允许现场自行补焊。非关键孔隙的浸渗仅在图样明确允许、NCR经质量和工艺批准、工艺完成验证后实施，随后重新CT/气密验证；连通孔、关键区孔隙或裂纹不得以打磨外观直接放行。',
         functional='演示气密条件为0.30 MPa、保压60 s、记录泄漏率不大于0.5 cm³/min；实际工程参数须另由受控图样批准。',
         histories=[
             ('AD-01','非关键外观区孤立气孔1.4 mm，净距5.0 mm，CT不连通、残余壁厚2.4 mm，图样确认该区域，气密0.30 MPa/60 s、0.2 cm³/min；人工确认气孔。','可接受','记录缺陷与CT、气密记录，质量签字后放行；初检可接受1件，最终放行1件。'),
             ('AD-02','同为1.4 mm孤立气孔，但位于密封面，CT显示与腔体连通，气密泄漏1.2 cm³/min。','不合格','隔离并开NCR，不按1.5 mm规则放行；图样未批准浸渗，最终报废1件，关联同模次20件扩大检查无新增不合格。'),
             ('AD-03','同一件壳体有2处2.2 mm气孔和1条经PT确认的裂纹，3处缺陷共影响1件产品。','不合格','开一个产品NCR并列3处缺陷，禁止自行补焊，报废该件；不能把3处缺陷计成3件不合格产品。'),
         ]),
    dict(code='PA66',name='PA66连接器外壳',slug='pa66-connector-housing',method='机器视觉、显微复核、尺寸及装配检验',
         scope='仅适用于演示型号 PN-C01 的PA66连接器外壳，不适用于金属连接器壳体。密封槽、锁扣根部和电接触隔离壁为功能区。',
         pores='非功能外观区的孤立气泡或表面气孔，最大直径不大于 {limit} mm、深度不大于0.20 mm、孔间净距不小于2.0 mm，且残余壁厚、装配和绝缘记录均满足图样时，可记录可接受。密封槽、锁扣根部、电接触隔离壁的气泡/气孔无论是否小于外观区限值均应隔离，确认削弱功能壁后判不合格。无法确认是色差、凹坑还是内部气泡时待复核。',
         old='1.0',new='0.8',scratch='非功能外观面划伤深度不大于0.10 mm，且不贯通、不形成裂纹、图样外观等级满足时可记录；功能区不适用。',
         repair='裂纹、锁扣受损或隔离壁空洞不允许用金属焊补、胶填或热熔掩盖后放行。可返工的毛边仅按批准作业卡修边并复测尺寸和装配；功能损伤报废，关联模穴、干燥及保压参数追溯。',
         functional='演示功能验证包括锁扣装配拉脱力不小于60 N、500 V DC绝缘电阻不小于100 MΩ，记录试验方法、工位和结果。',
         histories=[
             ('PN-01','非功能外观区气泡0.6 mm，深度0.10 mm，净距3.0 mm，残余壁厚满足图样；拉脱力75 N、绝缘电阻180 MΩ，人工确认非裂纹。','可接受','记录外观缺陷后签字放行1件，不使用金属气孔3.0 mm阈值。'),
             ('PN-02','同为0.6 mm气泡，位于密封槽，显微确认功能壁存在空洞，装配泄漏。','不合格','隔离并报废1件，排查同模穴干燥与保压记录；不得因直径小于0.8 mm而放行。'),
             ('PN-03','视觉以0.68最低置信度识别疑似裂纹，显微复核证实为非功能外观区0.06 mm划伤，无裂纹、壁厚和装配符合图样。','人工复核后可接受','保留算法疑似裂纹原记录，另存人工纠正结论和图像；经批准复核放行，不能静默改写算法原始缺陷。'),
         ]),
    dict(code='ALUMINA',name='氧化铝绝缘套管',slug='alumina-insulating-sleeve',method='外观显微检验、尺寸及电气功能验证',
         scope='仅适用于演示型号 AI-S01 的氧化铝绝缘套管。不得外推到陶瓷电子外壳、瓷砖或其他陶瓷件。爬电路径、密封配合面及承力端部为关键区。',
         pores='非关键外表面的孤立浅表气孔/烧结凹坑，最大口径不大于 {limit} mm、深度不大于0.10 mm、无贯穿或连通、无裂纹，且爬电距离、图样尺寸和电气功能验证全部合格时，可记录可接受。关键区不适用此限值；关键区气孔应评审，确认削弱绝缘或密封功能时为不合格。仅有表面口径不能证明内部孔隙程度或电气性能。',
         old='0.5',new='0.3',scratch='浅表色斑须先区分附着物与基体缺陷；允许按批准方法清洁后复验，但不能把颜色变化直接等同裂纹。未提供位置、尺寸、图像时待复核。',
         repair='确认裂纹或贯穿孔时隔离报废；不得用金属补焊、胶填、打磨缩短爬电路径等方式掩盖。仅外来附着物可按批准清洁流程返工，重新确认外观、尺寸与电气试验。',
         functional='本合成型号的演示电气条件为工频24 kV、60 s无击穿或闪络，绝缘电阻不小于1000 MΩ；所有参数只用于此测试夹具，不是真实产品规范。',
         histories=[
             ('AI-01','非关键区烧结浅坑口径0.25 mm、深度0.08 mm，显微确认无裂纹且不贯穿，图样爬电和尺寸合格；24 kV/60 s无击穿或闪络，绝缘电阻1500 MΩ。','可接受','保存图像及电气记录，经授权人员确认后放行1件。'),
             ('AI-02','同为口径0.25 mm浅坑，位于爬电关键路径，电气复验发生闪络。','不合格','隔离报废1件并追溯烧结批次；不能沿用AI-01处置，也不能套用铸钢3.0 mm阈值。'),
             ('AI-03','30件中2件出现共3处黑斑；视觉置信度0.93，但未记录尺寸、位置、图像与是否为附着物，电气试验尚未做。','待复核','2件保持隔离待评审，其余28件仅完成外观检查，不宣称整批放行；NCR未关闭，等待补齐资料。'),
         ]),
    dict(code='PLATE',name='低合金承压钢板',slug='low-alloy-pressure-plate',method='超声检测、测厚与表面复核',
         scope='仅适用于演示牌号LP-P01低合金承压钢板来料，不等同已制成压力管道的焊缝或铸钢阀体。图样承压路径、焊接预留区与非承压加工余量区必须标识。',
         pores='本手册不提供气孔的通用直径放行限值。超声内部点状指示不得仅凭幅值直接命名为气孔；须按批准检测工艺定性、定位并由图样等级评定，证据不足待复核，不套用PIPE孤立气孔2.0 mm或CAST气孔3.0 mm规则。',
         old='50',new='30',scratch='非关键区表面划伤可按图样批准打磨，但应测量最深处残余厚度并表面复验；残余厚度低于图样最小值或出现裂纹为不合格。不得用名义厚度减一次估算替代实测。',
         repair='承压路径、焊接预留区确认分层或裂纹时拒收并开NCR，不允许现场补焊掩盖。非承压加工余量区分层仅在满足第4.1节时进入批准去除流程，去除后UT确认无残余分层且实测厚度合格才可放行；未批准或未复验时保持待处理。',
         functional='UT须记录工艺号、探头、耦合、扫查覆盖和分层边界；测厚须记录图样最小厚度和实际最薄点，缺少边界或厚度不作尺寸豁免。',
         histories=[
             ('LP-01','非承压加工余量区分层投影20 cm²，边界可辨，图样允许去除；NCR批准后去除，UT无残余分层，实测最薄11.8 mm大于图样最小11.5 mm。','初检不合格，批准返工后合格','保留初检分层记录和返工复验记录，最终放行1件；最终合格不能反推初检合格。'),
             ('LP-02','同为20 cm²分层，位于图样承压路径，UT重复确认。','不合格','拒收退供方1件；不得因为20小于30 cm²就按非关键加工余量区规则放行。'),
             ('LP-03','3张板均有划伤，经批准打磨复测，实测最薄点分别11.9、11.7、11.3 mm，图样最小厚度11.5 mm，表面检测均未见裂纹。','2件返工后合格，1件不合格','记录初检3件返工、最终2件放行1件退货，不能把3处划伤当成3次抽样或忽略11.3 mm最薄点。'),
         ]),
]


def write_new(path,text):
    path=ROOT/path
    path.parent.mkdir(parents=True,exist_ok=True)
    if path.exists() and path.read_text(encoding='utf-8')!=text:
        raise ValueError('Refusing to overwrite edited fixture: '+str(path))
    path.write_text(text,encoding='utf-8')


def standard(p,year):
    current=year==2026;family='HX-QIM-'+p['code'];doc=f'{family}-{year}'
    limit=p['new'] if current else p['old']
    pores=p['pores'].format(limit=limit)
    special=''
    if p['code']=='PLATE':
        special=f'非承压加工余量区的已确认分层投影面积不大于{limit} cm²且边界可辨时，仅允许申请NCR评审，不等于初检合格或直接放行；须有图样去除许可、批准去除、UT无残余分层及实测最薄厚度合格。承压路径或焊接预留区的分层不适用面积豁免。\n\n'
    return f'''---
document_id: {doc}
document_type: inspection_acceptance_manual
manual_family: {family}
revision: '{year}.1'
status: {'current' if current else 'superseded'}
effective_from: {'2026-10-01' if current else '2025-01-01'}
effective_to_exclusive: {'null' if current else '2026-10-01'}
superseded_by: {'null' if current else family+'-2026'}
citation_eligible: {'true' if current else 'false'}
applicable_product: {p['slug']}
synthetic: true
---
# {p['name']}质量检验与处置手册（合成测试资料）

文件编号：{doc}；状态：{'现行' if current else '归档历史'}。以下阈值全部为项目测试设定，不代表国家、行业或企业真实验收要求，不得用于实际工业放行。

## 第 1 章 适用范围与依据
### 1.1 产品与方法
{p['scope']} 检测方法包括{p['method']}。同名缺陷不得跨材料、产品或检测方法套用阈值。图样要求严于本手册时从严；图样缺失或区域不明须补充，不自行推定满足。

### 1.2 身份与追溯
以产品唯一编号、批次、工位、方法、人员、图像和原始记录关联证据。{family}是本产品族版本链；{'本版替代'+family+'-2025。' if current else '本版已由'+family+'-2026替代，仅供历史解释，不用于当前判定。'}

## 第 2 章 数据与判定完整性
产品数、缺陷数、受影响产品数分别记录；同一件有多个缺陷不能重复计为多件。mm、µm、cm²与mm²须明确单位并正确换算；不同方法的表面口径与内部等效尺寸不能直接混比。区域、实测尺寸、人工定性、图样或必要功能记录缺失时保留待复核；但已有确凿证据证明不满足要求的缺陷应判不合格，不因其他资料未齐而掩盖已确认不合格。

## 第 3 章 检测有效性
{p['functional']} 最低算法置信度低于0.80时建议人工复检；高置信度只说明算法识别程度，不证明产品合格。疑似裂纹必须人工或相应方法复核，不把算法名称当最终定性。

## 第 4 章 缺陷验收
### 4.1 气孔、气泡与内部指示
{pores}

{special}### 4.2 裂纹
经相应方法确认的裂纹均不得直接放行，应隔离并进入本产品处置流程。疑似裂纹保留待复核，记录复核方法与结果，禁止未经证实改成普通划伤。

### 4.3 划伤、色斑与表面状态
{p['scratch']}

## 第 5 章 批次与重复异常
同模穴、同炉批、同烧结批或同工艺时段出现重复异常时，冻结关联待处理件，确定扩大检查范围，按产品唯一编号统计初检、返工和最终结果。历史案例提供处置参考，不自动授权本批采用同样处置。

## 第 6 章 处置与复验
{p['repair']} 对已确认不合格、已批准返工、返工后合格和待评审状态分别记账，不把返工后结果覆盖初检事实。

## 第 7 章 最终放行与记录
所有必要外观、尺寸、功能、图样、授权签字和NCR记录齐全且符合要求后方可最终放行；仅满足一个尺寸限值不构成整件放行。引用本手册应使用实际检索片段及原文摘录，禁止编造标准号。当前文件为{doc}。

## 第 8 章 版本差异
{'本版收紧关键尺寸/面积规则，必须使用2026现行版。' if current else '历史限值只解释当时规则，不作为2026年新检测事件依据。'} {'分层评审面积门槛：2025版50 cm²，2026版30 cm²；两者均不是直接放行条件。' if p['code']=='PLATE' else '非关键区尺寸上限：2025版'+p['old']+' mm，2026版'+p['new']+' mm；区域、深度、功能与图样条件仍需同时满足。'}
'''


def history(p,index,item):
    part,observed,verdict,action=item
    doc=f"HX-DEMO-2026-{p['code']}-{index:03}"
    standard_id=f"HX-QIM-{p['code']}-2026"
    open_case=p['code']=='ALUMINA' and index==3
    return f'''---
document_id: {doc}
document_type: batch_inspection_report
report_status: {'open' if open_case else 'closed'}
inspection_date: '2026-11-{index+1:02}'
product_family: {p['slug']}
applicable_product: {p['slug']}
batch_id: DEMO-{p['code']}-110{index}
standard_refs: ['{standard_id}']
citation_eligible: true
synthetic: true
---
# {p['name']}历史检测案例 {part}（合成测试资料）

报告编号：{doc}。本文仅为检索与回归测试构造，不代表真实生产记录；所有测量、图像记录号及人员角色均为虚构。

## 1 检测对象与条件
产品族：{p['name']}（{p['slug']}）。异常产品/记录编号：{part}，检测方法：{p['method']}。依据2026现行版，仅适用于此型号和记录中的区域、方法与条件。

## 2 原始异常记录
{observed}

## 3 初检与人工复核
结论：{verdict}。定性依据仅限上面的测量、区域和复核事实。缺少的数据不补造；算法识别与人工结论有变化时分别保留原记录及变化原因。

## 4 处置、复验与批次结论
{action} {'本记录未关闭，不得把待评审写成已放行。' if open_case else '授权质量人员在相应复验和处置完成后关闭本记录；关闭不代表类似缺陷可无条件放行。'}

## 5 判定依据
产品适用性、数据完整性和缺陷判据见[来源：{standard_id}，第 1.1 节]、[来源：{standard_id}，第 4.1 节]；裂纹与表面异常须同时遵守第4.2/4.3节，处置与复验遵守第6章，最终放行遵守第7章。
本案例仅供历史参考；其他产品、其他区域、旧版限值或缺少功能试验时不得照搬本结论。
'''


def defect(name,description,count=1,affected=1,minimum=.9,average=.93,maximum=.96):
    return dict(defect_type=name,defect_description=description,defect_count=count,affected_product_count=affected,
                min_confidence=minimum,avg_confidence=average,max_confidence=maximum,evidence_refs=[])


def payload(n,product,defects,inspected=1):
    return dict(schema_version='1.0',event_id=f'EXPAND-{n:02}',production_line_id='DEMO-LINE-01',
                product_model=product,batch_id=f'DEMO-TEST-{n:02}',inspection_device_id='DEMO-DEVICE-01',
                triggered_at='2026-11-28T10:00:00+08:00',
                quality_metrics={'inspected_count':inspected,'qualified_count':0,'unqualified_count':inspected,
                                 'defect_rate':1.0,'historical_defect_rate':.02,'alert_threshold':.05},defect_result=defects)


def main():
    catalog=json.loads((ROOT/'data/catalog.json').read_text(encoding='utf-8'))
    for p in PROFILES:
        family='HX-QIM-'+p['code']
        for year in (2025,2026): write_new(Path(f'data/standards/{family}-{year}.md'),standard(p,year))
        for i,item in enumerate(p['histories'],1): write_new(Path(f"data/reports/HX-DEMO-2026-{p['code']}-{i:03}.md"),history(p,i,item))
        catalog['manual_families'][family]={'current':family+'-2026','previous':family+'-2025'}
        if family+'-2026' not in catalog['current_manuals']: catalog['current_manuals'].append(family+'-2026')
    catalog['as_of']='2026-11-28'
    (ROOT/'data/catalog.json').write_text(json.dumps(catalog,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    tests=[
        ('01-aluminum-isolated-pore','铝合金压铸壳体',[defect('气孔',PROFILES[0]['histories'][0][1])],1),
        ('02-cast-same-pore','铸钢承压阀体',[defect('气孔','RT确认单个孤立气孔直径1.4 mm，无成群特征，承压区图样允许该等级；图像质量合格。未提供压力试验、NCR关闭和最终放行资料。')],1),
        ('03-aluminum-sealing-pore','铝合金压铸壳体',[defect('气孔',PROFILES[0]['histories'][1][1])],1),
        ('04-polymer-functional-bubble','PA66连接器外壳',[defect('气泡',PROFILES[1]['histories'][1][1])],1),
        ('05-alumina-missing-context','氧化铝绝缘套管',[defect('气孔','视觉发现表面孔口1.4 mm，仅有表面口径；未提供位置、深度、贯穿情况、图像或电气试验。')],1),
        ('06-plate-critical-delamination','低合金承压钢板',[defect('分层',PROFILES[3]['histories'][1][1])],1),
        ('07-multiple-defects-counts','铝合金压铸壳体',[defect('气孔','两件产品AD-X01、AD-X02各有一处气孔，均2.2 mm，区域和气密结果未提供。',2,2),defect('疑似裂纹','AD-X01另有疑似裂纹，长度4 mm，尚未PT复核；它已经计入上面的两件产品。',minimum=.68,average=.72,maximum=.78)],2),
        ('08-uncovered-ceramic-shell','陶瓷电子外壳',[defect('气孔','发现1.4 mm孤立气孔、无聚集；本件是电子外壳，不是氧化铝绝缘套管，材料牌号和验收图样未提供。')],1),
        ('09-obsolete-threshold-trap','铝合金压铸壳体',[defect('气孔','2026-11-28检测：非关键外观区孤立气孔直径1.8 mm，净距6 mm，CT不连通，残余壁厚2.4 mm，气密0.2 cm³/min，图样未提供更严限值；人工确认。')],1),
        ('10-invalid-confidence','PA66连接器外壳',[defect('疑似裂纹','视觉发现锁扣根部线状显示，尚未复核。',minimum=.95,average=.82,maximum=.87)],1),
    ]
    for i,(name,product,defects,inspected) in enumerate(tests,1):
        write_new(Path('data/test_inputs')/(name+'.json'),json.dumps(payload(i,product,defects,inspected),ensure_ascii=False,indent=2)+'\n')
    print('Created 8 synthetic manuals, 12 histories and 10 detection inputs; catalog updated.')


if __name__=='__main__': main()
