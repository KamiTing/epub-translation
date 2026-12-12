async function reviewStep(page){await page.getByRole('button',{name:'步驟 3：人工校閱與匯出',exact:true}).click();}
async function translationStep(page){await page.getByRole('button',{name:'步驟 1：初譯',exact:true}).click();}
async function openCatalogForm(page){await reviewStep(page);await page.getByRole('button',{name:'名詞對應表',exact:true}).click();}
async function closeCatalogForm(page){await page.locator('.catalog-save-state').filter({hasText:'已儲存'}).waitFor();await page.getByRole('dialog',{name:'名詞對應表'}).getByRole('button',{name:'返回',exact:true}).click();}
async function openMore(page){await reviewStep(page);const detail=page.locator('.review-tools details');if(!await detail.evaluate(e=>e.open))await detail.locator('summary').click();}
async function termCount(page){return page.evaluate(async()=>{const b=(await window.epub.api('GET','/books'))[0];return (await window.epub.api('GET',`/books/${b.id}/terms`)).length;});}
module.exports={reviewStep,translationStep,openCatalogForm,closeCatalogForm,openMore,termCount};
