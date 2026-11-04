<script module lang="ts">
  export const VARIANTS = ['plain', 'raised'] as const;
</script>

<script lang="ts">
  interface Props {
    title: string;
    count?: number;
  }
  let { title, count = 0, ...rest }: Props = $props();
  const { theme: [primary] } = $state({ theme: ['blue'] });
  let open = $state(false);

  function toggle() {
    const { inner } = rest;
    open = !open;
  }
</script>

{#snippet header(text: string)}
  <h2>{text}</h2>
  {#snippet badge()}<span>{count}</span>{/snippet}
{/snippet}

<List items={[1, 2]}>
  {#snippet row(item)}<li>{item}</li>{/snippet}
</List>

<button onclick={toggle}>{@render header(title)}</button>

<style>
  button { color: red; }
</style>
