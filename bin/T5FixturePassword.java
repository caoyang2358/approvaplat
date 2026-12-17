import org.springframework.security.crypto.bcrypt.BCryptPasswordEncoder;

/** One ephemeral test login. Never put plaintext on the command line or in the evidence. */
class T5FixturePassword {
    public static void main(String[] args) throws Exception {
        System.out.print(new BCryptPasswordEncoder().encode(new java.io.BufferedReader(
                new java.io.InputStreamReader(System.in)).readLine()));
    }
}
