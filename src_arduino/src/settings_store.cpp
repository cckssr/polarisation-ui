#include "settings_store.h"

#include <Preferences.h>

namespace
{
  const char *const kNamespace = "goniometer";
  const char *const kPdtiaIdKey = "pdtiaId";
}

String settingsStore::pdtiaId()
{
  Preferences prefs;
  // Opened read-write: a read-only open of a namespace that does not exist yet fails
  // and logs an NVS error.
  if (!prefs.begin(kNamespace, false))
    return String();
  String id = prefs.getString(kPdtiaIdKey, "");
  prefs.end();
  return id;
}

bool settingsStore::setPdtiaId(const String &id)
{
  Preferences prefs;
  if (!prefs.begin(kNamespace, false))
    return false;
  bool ok = prefs.getString(kPdtiaIdKey, "") == id;
  if (!ok)
    ok = prefs.putString(kPdtiaIdKey, id) == id.length();
  prefs.end();
  return ok;
}
