const qty = document.querySelector('#qty');
document.querySelector('#apply').addEventListener('click', () => {
  const count = Number(qty.value[0]);
  document.querySelector('#total').textContent = '$' + 7 * count;
});
