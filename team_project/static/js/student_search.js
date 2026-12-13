// 学生ホーム: 「現在地を使う」でブラウザの位置情報を取り、緯度・経度を入れて探す
(function () {
    const button = document.getElementById('use-location');
    const form = document.getElementById('search-form');
    if (!button || !form) return;
    const lat = document.getElementById('search-lat');
    const lng = document.getElementById('search-lng');
    const status = document.getElementById('location-status');
    const near = form.querySelector('input[name="near"]');

    // 場所を手で入れ直したら、前の現在地は使わない
    near.addEventListener('input', () => { lat.value = ''; lng.value = ''; });

    button.addEventListener('click', () => {
        if (!navigator.geolocation) {
            status.textContent = 'このブラウザでは現在地を使えません。場所を入れてください。';
            return;
        }
        status.textContent = '現在地を調べています…';
        navigator.geolocation.getCurrentPosition(
            (pos) => {
                lat.value = pos.coords.latitude.toFixed(6);
                lng.value = pos.coords.longitude.toFixed(6);
                near.value = '';
                // 距離が「指定なし」なら、1km以内を選んでおく
                const any = form.querySelector('input[name="km"][value=""]');
                const one = form.querySelector('input[name="km"][value="1"]');
                if (any && any.checked && one) one.checked = true;
                form.submit();
            },
            () => {
                status.textContent = '現在地を取得できませんでした。場所を入れてください。';
            },
            { enableHighAccuracy: false, timeout: 10000, maximumAge: 60000 }
        );
    });
})();
