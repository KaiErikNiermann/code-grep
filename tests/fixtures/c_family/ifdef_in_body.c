static int
pick (const char *name)
{
  if (name == 0)
    return 0;
#ifdef HAVE_B
  else if (name[0] == 'b')
    return 2;
#endif
  else if (name[0] == 'c')
    return 3;
#ifdef HAVE_D
  else if (name[0] == 'd')
    return 4;
#endif
  else if (name[0] == 'h')
    {
      puts ("Supported:\n"
#ifdef HAVE_B
            "  b - the b one\n"
#else
            "  b - disabled\n"
#endif
            "  c - the c one\n"
#ifdef HAVE_D
            "  d - the d one\n"
#else
            "  d - disabled\n"
#endif
            "  h - this help\n");
    }
  return 1;
}

static int
interrupt (int flag)
{
#ifdef HAVE_SIGACTION
  if (sigaction (flag) < 0) {
#else
  if (siginterrupt (flag) < 0) {
#endif
    return -1;
  }
  return 0;
}

static int
after (void)
{
#if 0
  never ();
#endif
  return 1;
}
