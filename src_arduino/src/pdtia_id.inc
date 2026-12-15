// PD-TIA device-id validation.
//
// #included (not compiled as its own translation unit) so both scpi.cpp and
// test/test_scpi_parser.cpp compile this exact source against their own String
// implementation, like scpi_parse.inc. The parser upper-cases every parameter,
// so only upper-case letters can arrive here.

const unsigned int PDTIA_ID_MAX_LEN = 16;

// True for 1-16 characters of A-Z, 0-9, '-' and '_'.
bool pdtiaIdValid(const String &id)
{
  const unsigned int n = id.length();
  if (n == 0 || n > PDTIA_ID_MAX_LEN)
    return false;
  for (unsigned int i = 0; i < n; ++i)
  {
    const char c = id.charAt(i);
    const bool ok = (c >= 'A' && c <= 'Z') || (c >= '0' && c <= '9') || c == '-' || c == '_';
    if (!ok)
      return false;
  }
  return true;
}
