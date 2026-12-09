// 安心ルールの「大きく表示」: 押すと画面いっぱいに表示し、もう一度押すと元に戻る
(() => {
    const box = document.getElementById('safety-rules');
    const button = document.getElementById('safety-rules-toggle');
    if (!box || !button) return;

    button.addEventListener('click', () => {
        const on = box.classList.toggle('is-fullscreen');
        button.textContent = on ? '元に戻す' : '大きく表示';
    });
})();
