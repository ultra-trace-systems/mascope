- **A target compound sent with a null name no longer fails.** Creating a
  compound with `"target_compound_name": null` answered 500; it is created
  as a compound with no name is. An edit that clears the name while changing
  the formula no longer answers 500 either: the compound is recreated under
  the new formula with no name.
