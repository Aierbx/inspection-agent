const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const vm=require('node:vm');

test('running chat allows supplements while protecting report selection',()=>{
    const elements=new Map();
    function element(id){
        if(!elements.has(id)) elements.set(id,{disabled:false,hidden:false,label:{textContent:''},
            classList:{toggle(){}},querySelector(){return this.label;}});
        return elements.get(id);
    }
    const context=vm.createContext({document:{getElementById:element}});
    vm.runInContext(fs.readFileSync('app/workbench/studio.js','utf8'),context);
    context.lockChat(true);
    assert.equal(element('chat-input').disabled,false);
    assert.equal(element('chat-send').disabled,false);
    assert.equal(element('chat-message-mode').hidden,false);
    assert.equal(element('canvas-version-select').disabled,true);
    context.lockChat(false);
    assert.equal(element('chat-message-mode').hidden,true);
    assert.equal(element('canvas-version-select').disabled,false);
});
