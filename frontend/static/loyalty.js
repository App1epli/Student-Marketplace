(() => {
  const configElement = document.querySelector('#reward-config');
  if (!configElement) return;
  const config = JSON.parse(configElement.textContent);
  const t = window.marketplaceTranslate;
  const form = document.querySelector('#checkout-form');
  if (!form) return;
  const buyer = document.querySelector('#buyer-id');
  const input = document.querySelector('#reward-points-input');
  const applied = document.querySelector('#applied-reward-points');
  const apply = document.querySelector('#reward-apply');
  const remove = document.querySelector('#reward-remove');
  const feedback = document.querySelector('#reward-feedback');
  const pay = document.querySelector('#pay-button');
  let revision = 0;

  const reset = () => {
    // All monetary display values originate from the server; no discount or
    // cashback arithmetic is performed in the browser.
    applied.value = '0';
    input.value = '0';
    document.querySelector('#reward-discount').textContent = '0.00 ₸';
    document.querySelector('#reward-payable').textContent = config.original;
    document.querySelector('#reward-cashback').textContent = `${buyer.value === config.buyer ? config.cashback : 0} ${t('points')}`;
    pay.dataset.total = config.original;
    remove.disabled = true;
  };
  const updateAvailability = () => {
    const eligible = buyer.value === config.buyer;
    input.disabled = !eligible;
    apply.disabled = !eligible;
    form.dataset.rewardBusy = 'false';
    form.dispatchEvent(new Event('reward-updated'));
  };
  const requestQuote = async requested => {
    if (buyer.value !== config.buyer || form.dataset.rewardBusy === 'true') return;
    const requestRevision = ++revision;
    form.dataset.rewardBusy = 'true';
    apply.disabled = remove.disabled = true;
    form.dispatchEvent(new Event('reward-updated'));
    feedback.textContent = t('Updating reward summary…');
    feedback.classList.remove('reward-feedback-error');
    feedback.setAttribute('aria-busy', 'true');
    try {
      const response = await fetch(config.url, {
        method: 'POST', credentials: 'same-origin', cache: 'no-store',
        headers: { 'X-CSRFToken': document.querySelector('meta[name="csrf-token"]').content },
        body: new URLSearchParams({ points: requested })
      });
      const data = await response.json();
      if (requestRevision !== revision) return;
      if (!response.ok) {
        const failure = new Error(data.error || t('Could not update rewards. Please try again.'));
        failure.rewardSafe = true;
        throw failure;
      }
      applied.value = String(data.redeemed);
      input.value = String(data.redeemed);
      input.max = String(data.maximum);
      document.querySelector('#reward-discount').textContent = data.discount_display;
      document.querySelector('#reward-payable').textContent = data.payable_display;
      document.querySelector('#reward-cashback').textContent = `${data.cashback} ${t('points')}`;
      pay.dataset.total = data.payable_display;
      feedback.textContent = t('Applied {points} reward points.', { points: data.redeemed });
    } catch (error) {
      if (requestRevision !== revision) return;
      feedback.textContent = error.rewardSafe ? error.message : t('Could not update rewards. Please try again.');
      feedback.classList.add('reward-feedback-error');
    } finally {
      if (requestRevision === revision) {
        updateAvailability();
        remove.disabled = applied.value === '0';
        feedback.removeAttribute('aria-busy');
      }
    }
  };
  apply.addEventListener('click', () => {
    if (input.reportValidity()) requestQuote(input.value);
  });
  remove.addEventListener('click', () => requestQuote('0'));
  buyer.addEventListener('change', () => {
    ++revision;
    reset();
    feedback.textContent = '';
    feedback.removeAttribute('aria-busy');
    updateAvailability();
  });
  // Browsers may restore hidden form values when returning from a receipt.
  window.addEventListener('pageshow', () => { ++revision; reset(); updateAvailability(); });
  updateAvailability();
})();
